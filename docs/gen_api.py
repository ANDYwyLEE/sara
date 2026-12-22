#!/usr/bin/env python3
"""Write docs/agents.md, the manual of Sara's commands for programs and AI agents, from api.py's table: it is what
`sara api` prints, so the page and the program never drift apart.

    python docs/gen_api.py              (run from the repository root with the venv active)
    python docs/gen_api.py --check      exit 1 when docs/agents.md is out of date (used by CI)
    python docs/gen_api.py --examples   run every example of the table against the cameras of tests/api_world.py
                                        (a fixed clock, in UTC), write their output into api.py, then the page
"""
import os
import pprint
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))      # the package, installed or not
PAGE = os.path.join(ROOT, "docs", "agents.md")


def run_examples():
    """{"cmd args": {"stdout", "exit"}} of every example in the table, run against the made-up cameras."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, os.path.join(ROOT, "tests"))
    from sara import api
    import api_world
    if not api_world.utc():
        sys.exit("--examples needs a system whose time zone can be set (time.tzset)")
    out = {}
    with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as d2:
        world = api_world.World(d)
        windows = api_world.World(d2, windows=True)     # (screens and place: cameras with windows on two monitors)
        for cmd in api.ORDER:
            for args, _ in api.examples(cmd):
                got = (world if cmd in api.HTTP_COMMANDS else windows).run(f"{cmd} {args}")
                got.pop("file", None)               # (where sara stream's video went: a scratch folder)
                out[f"{cmd} {args}".strip()] = got
    with tempfile.TemporaryDirectory() as d:
        world = api_world.World(d)                  # (afresh: the notes the examples above wrote are not in it)
        with world.serving(notes=True):             # the examples over HTTP: a real sara serve on a free port
            for ex in api.HTTP_EXAMPLES:
                out[api.http_example_key(ex)] = world.example(ex[0], ex[2], *ex[3:])
    return out


def write_examples(examples):
    path = os.path.join(ROOT, "src", "sara", "api.py")
    text = open(path, encoding="utf-8").read()
    body = "EXAMPLES = " + pprint.pformat(examples, width=116, sort_dicts=True)
    new = re.sub(r"(# <examples>\n).*?(\n# </examples>)", lambda m: m.group(1) + body + m.group(2), text, flags=re.S)
    if new == text and body not in text:
        sys.exit("api.py: the markers `# <examples>` and `# </examples>` are missing")
    open(path, "w", encoding="utf-8").write(new)


def main(argv):
    if "--examples" in argv:
        write_examples(run_examples())
        print("api.py: examples written")
        import importlib
        from sara import api
        importlib.reload(api)
    from sara import api
    text = api.manual()
    if "--check" in argv:
        if not os.path.exists(PAGE) or open(PAGE, encoding="utf-8").read() != text:
            sys.exit("docs/agents.md is out of date; run python docs/gen_api.py")
        print("docs/agents.md is current")
        return 0
    with open(PAGE, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"docs/agents.md: {len(text.splitlines())} lines from api.py")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
