"""`sara stream`'s _Stopper on Windows cancels the main thread's I/O (CancelSynchronousIo) from threads of its own:
a read that waits, or a write the reader no longer takes.  Deciding to cancel and the cancel are one step against
the main thread's changes of `done` and `writing` (one lock): no cancel starts after restore() has returned, and
none lands in a picture's write that began after the decision.  Driven here on every platform with _win_cancel
replaced (the threads that call it exist on Windows alone)."""
import threading
import time
import types

from sara import cams


class FakeCancel:
    """_win_cancel that counts its calls and holds the first one until `go` is set."""
    def __init__(self):
        self.calls, self.entered, self.go = 0, threading.Event(), threading.Event()

    def __call__(self, thread_id=None, handle=None):
        self.calls += 1
        self.entered.set()
        assert self.go.wait(10)


def started(target, *args):
    th = threading.Thread(target=target, args=args, daemon=True)
    th.start()
    return th


def test_no_cancel_starts_after_restore_and_restore_waits_for_one_in_flight(monkeypatch):
    fake = FakeCancel()
    monkeypatch.setattr(cams, "_win_cancel", fake)
    stop = cams._Stopper()
    canceller = started(stop._cancel_reads, types.SimpleNamespace(s=None, f=None))
    assert fake.entered.wait(5)                             # a cancel in flight ...
    restoring = started(stop.restore)
    restoring.join(0.3)
    assert restoring.is_alive()                             # ... holds restore() until it has finished
    fake.go.set()
    restoring.join(5)
    assert not restoring.is_alive() and stop.done
    calls = fake.calls
    canceller.join(3 * 0.25 + 1)
    time.sleep(3 * 0.25)
    assert not canceller.is_alive() and fake.calls == calls == 1    # none after restore() returned


def test_a_picture_s_write_does_not_begin_while_a_cancel_is_in_flight_and_is_not_cancelled(monkeypatch):
    fake = FakeCancel()
    monkeypatch.setattr(cams, "_win_cancel", fake)
    stop = cams._Stopper()
    canceller = started(stop._cancel_reads, types.SimpleNamespace(s=None, f=None))
    assert fake.entered.wait(5)
    writing = started(stop.set_writing, True)
    writing.join(0.3)
    assert writing.is_alive()                               # the write begins after the cancel, not inside it
    fake.go.set()
    writing.join(5)
    assert not writing.is_alive() and stop.writing
    calls = fake.calls
    time.sleep(3 * 0.25)
    assert fake.calls == calls                              # no read is cancelled while a picture is written
    stop.set_writing(False)
    deadline = time.monotonic() + 3
    while fake.calls == calls and time.monotonic() < deadline:
        time.sleep(0.02)
    assert fake.calls > calls                               # between pictures the cancels go on
    stop.restore()
    canceller.join(2)
    assert not canceller.is_alive()


def test_a_write_cut_off_after_its_time_is_cut_off_only_while_it_is_written(monkeypatch):
    fake = FakeCancel()
    fake.go.set()
    monkeypatch.setattr(cams, "_win_cancel", fake)
    stop = cams._Stopper()
    stop._cut_write()
    assert fake.calls == 0                                  # no picture being written: nothing to cut
    stop.set_writing(True)
    stop._cut_write()
    assert fake.calls == 1
    stop.restore()
    stop._cut_write()
    assert fake.calls == 1                                  # after restore(): never
