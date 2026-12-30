"""One camera: options (argv, or cameras.ini through --camera / --config), logging, the Qt application
and platform choice, SaraCore and the window, orderly shutdown."""
import os
import sys
import signal
import logging
import faulthandler

from .util import cpu_message      # util imports nothing compiled
if cpu_message():                 # PySide6 or numpy built for a newer CPU: importing them would end this
    sys.exit("sara: " + cpu_message())

try:
    from PySide6.QtCore import Qt, QMetaObject, QTimer, QSize
    from PySide6.QtGui import QGuiApplication, QSurfaceFormat, QIcon
except ImportError as e:          # Windows' Smart App Control refusing a module nobody signed (MSYS2's)
    from .util import policy_block, POLICY_HELP
    if not policy_block(e):
        raise
    sys.exit(f"sara: {e} {POLICY_HELP}")

from . import places    # noqa: E402  (where recordings and snapshots go)
from . import logsync   # installs logging.verbose / logging.trace before any module logs
from .util import (parse_time, mask_url, NATIVE_APP_ID, window_platform, no_display, NO_DISPLAY, utf8_stdio, MAC,
                  display_refuses,
                  driver_own_libgl, opengl_needs, opaque_windows)
from .saraargs import build_parser

ICONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)     # icons/sara-N.png, rendered by tools/gen_icon.py
WINDOWS_APP_ID = "ANDYwyLEE.Sara"


def app_icon():
    """Sara's icon for the task bar, the window switcher and the Dock. Each size is a file of its own, as
    the small ones are simpler drawings. The Dock shows the picture as it is, so macOS gets the one
    with the margin its own icons have."""
    icon = QIcon()
    if MAC:
        icon.addFile(os.path.join(ICONS, "sara-mac.png"))
    else:
        for size in ICON_SIZES:
            icon.addFile(os.path.join(ICONS, f"sara-{size}.png"), QSize(size, size))
    return icon


def own_taskbar_button():
    """Windows shows python.exe's icon on the task bar for every window of a process that has not named
    itself: with an application id of its own the button gets the window's icon, and Sara's windows
    are grouped apart from other Python programs."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOWS_APP_ID)
    except Exception as e:
        logging.debug(f"[Sara] no application id for the task bar: {e}")


def expand_camera(argv):
    """`--camera ID [--config FILE]`, as the launcher starts a camera: its URL, name and options are
    read from cameras.ini here, so they never appear on the command line, which every local user can
    read (ps). Returns (camera id or None, the arguments to parse, cameras.ini or None)."""
    if "--camera" not in argv:
        return None, list(argv), None
    from . import cams
    argv = list(argv)

    def take(flag):
        if flag not in argv:
            return None
        i = argv.index(flag)
        if i + 1 >= len(argv):
            sys.exit(f"{flag} needs a value")
        value = argv[i + 1]
        del argv[i:i + 2]
        return value

    cid, config = take("--camera"), take("--config") or cams.INI
    defaults, _, cameras = cams.load(config, quiet=True)
    cam = next((c for c in cameras if c.id == cid), None)
    if cam is None:
        sys.exit(f"--camera {cid}: no such camera in {config}")
    return cid, cams.camera_args(cam, defaults) + argv, config


def start_keeper(config, camera_id, core):
    """The camera's own enforcement of its `sara keep` rule, on a thread of its own: at its start, when the recorder
    has finished a file, and every hour.  Its folders are the ones it really uses; the other cameras' are read from
    cameras.ini at every run (a folder two cameras share is refused)."""
    from . import cams
    from . import keep
    defaults, _, cameras = cams.load(config, quiet=True)
    me = next(c for c in cameras if c.id == camera_id)
    act = getattr(core.vid_worker, "activity", None)
    folders = cams.keep_folders(me, defaults)
    folders["recording folder"] = os.path.abspath(core.recorder._folder())
    if act is not None and act.folder:
        folders["events folder"] = os.path.abspath(act.folder)

    def others():
        try:
            d, _, cs = cams.load(config, quiet=True)
        except SystemExit:
            return None                 # cameras.ini cannot be read now: this run deletes nothing
        return {c.id: cams.keep_folders(c, d) for c in cs if c.id != camera_id}

    keeper = keep.Keeper(config, camera_id, folders, others, activity=act)
    core.keeper = core.recorder.keeper = keeper
    keeper.start()
    return keeper


if __name__ == "__main__":
    utf8_stdio()             # logs/ID.log is this stdout: UTF-8 on Windows too, emoji and all
    if os.name != "nt":
        # A crash in compiled code (a driver, FFmpeg, Qt) ends the process without a word, or with one line of
        # glibc's: this writes what every thread was doing, file and line only, and the signal goes on as before.
        # Not on Windows: there it also reports exceptions that Qt and the sound system handle themselves.
        if sys.stderr is not None:
            try: faulthandler.enable()
            except (OSError, ValueError, RuntimeError): pass    # a stderr without a file
        from . import cams
        os.umask(cams.umask())   # recordings, snapshots, logs, window settings: this user's only (SARA_UMASK)
    camera_id, argv, config = expand_camera(sys.argv[1:])
    parser = build_parser()

    args = parser.parse_args(argv)

    # Validate the record segmentation interval
    try:
        record_interval = parse_time(args.record_interval)
    except ValueError as e:
        print(f'{str(e)}')
        sys.exit(-1)

    try:
        recent = parse_time(args.recent) if args.recent else 0
    except ValueError:
        print(f"--recent needs a time such as 90s, 5m or 1h, not {args.recent!r}")
        sys.exit(-1)

    # --motion-area, --motion-ignore: stop here, with words, where they cannot be what they say
    try:
        from . import keypictures
        motion_area = [keypictures.parse_region("--motion-area", r) for r in args.motion_area or []]
        motion_ignore = [keypictures.parse_region("--motion-ignore", r) for r in args.motion_ignore or []]
        keypictures.watched_cells(motion_area, motion_ignore, camera_id or args.camera_name or "the camera")
    except ValueError as e:
        print(str(e))
        sys.exit(-1)
    standby = None
    if args.standby:
        # `sara standby ID` (standby.py): of the camera's options in cameras.ini only its source, its --ffmpeg's input
        # side, its name, -l and its folders count.  It shows nothing, records nothing, streams nothing, writes no
        # events, encodes nothing and uses no GPU, whatever its opts say (-r, -t URL, -e, --events, --accel ...)
        from .standby import Standby
        standby = Standby(camera_id or args.camera_name or "camera")
        args.headless, args.opengl, args.auto_record, args.auto_audio = True, False, False, False
        args.target, args.encoder, args.accel, args.gpu = None, None, None, None
        args.events, args.events_dir, args.camera_events = False, None, False
        recent = standby.idle_s             # memory as long as the idle time; emptied at every disconnect
    shown = None
    if args.show:
        # `sara show ID` (showing.py): a window on the camera that runs already, and nothing but that.  Recording,
        # streaming, events and memory are the running camera's, whatever its opts say (-r, -t URL, --events ...);
        # its address is not opened, it names the window's remembered place
        if not camera_id:
            sys.exit("--show is what `sara show ID` starts a window with: it needs --camera ID")
        from .showing import Shown
        shown = Shown(camera_id)
        args.headless, args.auto_record = False, False
        args.target, args.encoder = None, None
        args.camera_events = False
        args.events, args.events_dir, motion_area, motion_ignore = False, None, [], []
        recent = 0

    # Validate the log level
    log_level = args.log_level
    if isinstance(log_level, str):
        log_level = log_level.upper()
        log_levels = ["CRITICAL", "ERROR", "WARNING", "INFO", "VERBOSE", "DEBUG", "TRACE"]
        if log_level not in log_levels:
            print(f"Invalid logging level. Please choose from {log_levels} or use a numeric value.")
            sys.exit(-1)
        # logsync names these levels "VERBO" and "TRACE" in the log lines; logging only knows numbers for them
        log_level = {"VERBOSE": logsync.VERBOSE_LEVEL, "TRACE": logsync.TRACE_LEVEL}.get(log_level, log_level)
    else:
        if not (0 <= log_level <= 50):
            print(f"Invalid logging level number: {log_level}. Use a value between 0 and 50.")
            sys.exit(-1)


    # Resolve directories
    output_dir = args.output_dir
    snapshot_dir = args.snapshot_dir or output_dir or places.pictures()     # ~/Pictures/Sara, ~/Videos/Sara (places.py)
    recording_dir = args.recording_dir or output_dir or places.videos()
    # absolute: `sara status` and `sara events` find the files from any folder
    events_dir = (os.path.abspath(args.events_dir or os.path.join(output_dir or ".", "events"))
                  if args.events or args.events_dir or args.camera_events else None)
    args.accel = None if not args.accel or args.accel.lower() == "none" else args.accel.lower()

    logging.basicConfig(
        stream=sys.stdout,
        level=log_level,
        format="%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%Y%m%d %H:%M:%S",
        force=True,
    )
    logging.debug(f"log_level={log_level}")
    logsync.setup_av_logging()
    logsync.install_excepthooks()

    logging.debug(f"Input Arguments: {[mask_url(a) for a in argv]}" + (f" (camera {camera_id})" if camera_id else ""))
    logging.debug(f"headless={args.headless}, auto_record={args.auto_record}, auto_audio={args.auto_audio}")
    logging.debug(f"camera_name={args.camera_name}, snapshot_dir={snapshot_dir}, recording_dir={recording_dir}")

    if args.headless:
        # no window: never depend on a display or compositor ([env] or the session may name one), or
        # `sara record` dies with the desktop session and cannot start from ssh or cron
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    else:
        if no_display(os.environ):
            logging.critical("❌ " + NO_DISPLAY[0].upper() + NO_DISPLAY[1:])
            sys.exit(-1)
        why = display_refuses(os.environ)
        if why:                      # Qt would abort here, with the advice to install it again
            logging.critical("❌ " + why[0].upper() + why[1:])
            sys.exit(-1)
        platform, note = window_platform(os.environ)     # XWayland on a Wayland session, whatever the desktop exports
        if platform:
            os.environ["QT_QPA_PLATFORM"] = platform
            logging.info(note)

    fmt = QSurfaceFormat()
    fmt.setAlphaBufferSize(0 if opaque_windows() else 8)      # no alpha where the screen is composited on the CPU
    fmt.setRenderableType(QSurfaceFormat.OpenGL)
    if args.opengl:
        # SaraGL's shaders ask for a 3.3 core context (macOS only offers 2.1 legacy otherwise); 3.1 will do
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)

    # Qt must not see Sara's options: on X11 it would consume --geometry (as an X geometry string,
    # overriding the window size), -display, -title, ...  Use QT_* environment variables instead.
    own_taskbar_button()
    app = QGuiApplication([sys.argv[0]])
    app.setOrganizationName("sara")        # settings: ~/.config/sara/sara.conf (cams.window_settings)
    app.setApplicationName("sara")
    app.setWindowIcon(app_icon())
    app.setDesktopFileName("sara")      # the app id Wayland compositors see (else the python binary's name)

    # PyOpenGL must use the context API of the window Qt made, or every GL call fails ("no valid
    # context"). It guesses from XDG_SESSION_TYPE, so in a Wayland login it picks EGL even for an
    # XWayland window, whose context is GLX unless QT_XCB_GL_INTEGRATION=xcb_egl.
    if app.platformName().startswith("wayland"):      # "wayland" or "wayland-egl"
        os.environ.setdefault("PYOPENGL_PLATFORM", "egl")
        app.setDesktopFileName(NATIVE_APP_ID)         # KWin rules from `sara layout export` match it
    elif app.platformName() == "xcb":
        egl = os.environ.get("QT_XCB_GL_INTEGRATION", "") == "xcb_egl"
        os.environ.setdefault("PYOPENGL_PLATFORM", "egl" if egl else "glx")
        if os.environ["PYOPENGL_PLATFORM"] == "glx" and driver_own_libgl():
            logging.debug("[Sara] libGL.so.1 is the GPU driver's own (no libglvnd): PyOpenGL uses it for GLX as well")

    from .saracore import SaraCore
    from .view import Sara
    from .saragl import SaraGL, opengl_offered

    logging.debug(f"[Sara] {mask_url(args.url)}")

    if args.opengl and not args.headless:
        # a GPU whose driver stops below OpenGL 2.1 (the first with the shader language Sara's shaders can be put in),
        # or offers OpenGL ES only: the window that needs no shader of Sara's draws there, so the camera is
        # shown, and the log says how
        have = opengl_offered()
        if have:
            logging.warning(f"[Sara] ⚠️ {opengl_needs(have)}: this window is drawn without --opengl "
                            f"(the CPU converts the pictures)")
            args.opengl = False
            plain = QSurfaceFormat()              # the default format had the 3.3 core profile in it
            plain.setAlphaBufferSize(0 if opaque_windows() else 8)
            plain.setRenderableType(QSurfaceFormat.OpenGL)
            QSurfaceFormat.setDefaultFormat(plain)

    core = SaraCore(
        url=args.url,
        fps=args.fps,
        opengl=args.opengl,
        accel=args.accel,
        gpu=args.gpu,
        headless=args.headless,
        auto_record=args.auto_record,
        encoder=args.encoder,
        auto_audio=args.auto_audio,
        camera_name=args.camera_name,
        snapshot_dir=snapshot_dir,
        recording_dir=recording_dir,
        record_interval=record_interval,
        ffmpeg=args.ffmpeg,
        target_url=args.target,
        recent=recent,
        events_dir=events_dir,
        motion_regions=(motion_area, motion_ignore),
        standby=standby,
        shown=shown,
    )

    if camera_id:
        from . import cams
        core.onvif_line = lambda: cams.onvif_of(config or cams.INI, camera_id)

    act = getattr(core.vid_worker, "activity", None)
    if args.camera_events and standby is None and shown is None and act is not None and act.folder:
        from .camevents import CameraEvents
        core.camera_events = CameraEvents(core.get_url(), core.onvif_line, act.folder)
        core.camera_events.start()

    sara = None
    if not args.headless:
        mode_name = "OpenGL (GPU)" if args.opengl else "Standard (CPU)"
        logging.info(f"Starting visual window in {mode_name} mode.")
        ViewClass = SaraGL if args.opengl else Sara
        sara = ViewClass(
            core,
            grid=args.grid_size,
            border=args.border,
            geometry=args.geometry,
            zoom=args.zoom,
            tile=args.tile,
        )
    else:
        # nobody owns a window: a fatal worker error must end the process
        core.exit_sig.connect(lambda: QTimer.singleShot(500, app.quit))

    # Ctrl-C / SIGTERM (sara stop) quit through the event loop; aboutToQuit saves the window
    # geometry/zoom that closeEvent would otherwise have persisted.
    if sara is not None:
        app.aboutToQuit.connect(sara.cleanup)

    # `sara keep`: a camera started from cameras.ini enforces its own rule (keep.py); one started by hand has none
    keeper = None
    if camera_id and config and standby is None and shown is None:      # (those write nothing: no rule to keep)
        keeper = start_keeper(config, camera_id, core)

    control = None
    if args.control:
        from .control import ControlServer
        control = ControlServer(args.control, camera_id or core.camera_name, core, sara, app.quit)
        if not control.listen():
            control = None

    # the view is connected before the worker starts so the first size signal is never missed
    core.start()

    t = QTimer(); t.start(200); t.timeout.connect(lambda: None)   # let Python see signals
    def signal_handler(sig, frame):
        a = QGuiApplication.instance()
        if a: QMetaObject.invokeMethod(a, "quit", Qt.QueuedConnection)
    signal.signal(signal.SIGINT, signal_handler)
    for name in ("SIGTERM", "SIGBREAK"):          # SIGBREAK: Windows Ctrl-Break, sent by sara stop
        sig = getattr(signal, name, None)
        if sig is not None:
            try: signal.signal(sig, signal_handler)
            except (ValueError, OSError): pass

    rt = app.exec()
    if keeper is not None:
        keeper.stop()
    if rt == 0 and getattr(sara, "gl_init_failed", False):
        rt = 1                                    # the window never worked: a launcher must see a failure
    if control is not None:
        control.close()
    if not core.stop() or core.vid_worker.isRunning():
        # stuck in a blocking open/resolve: destroying a running QThread aborts the process (SIGABRT,
        # a crash report); recordings and streams are closed already, so leave without it
        logging.warning("[Sara] decoder thread still busy at exit; leaving without waiting for it")
        logging.shutdown()
        os._exit(rt)
    logging.debug("Sara exited gracefully.\n")
    sys.exit(rt)
