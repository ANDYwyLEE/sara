"""The `sara` shell script: it starts the package (python -m sara, src on the path) with the venv's Python, and says what is needed when
that venv was made with a Python older than Sara's."""
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the shell launcher is for Linux and macOS")


def _tree(tmp_path, version):
    """A copy of the launcher next to a venv whose Python is a script that prints what it was given."""
    shutil.copy(os.path.join(ROOT, "sara"), tmp_path / "sara")
    (tmp_path / "venv" / "bin").mkdir(parents=True)
    if version:
        (tmp_path / "venv" / "lib" / f"python{version}" / "site-packages").mkdir(parents=True)
    py = tmp_path / "venv" / "bin" / "python"
    py.write_text('#!/bin/sh\necho "python ran: $*"\necho "path: $PYTHONPATH"\n')
    py.chmod(0o755)
    return subprocess.run(["sh", str(tmp_path / "sara"), "status"], capture_output=True, text=True)


@pytest.mark.parametrize("version", ["3.9", "3.11"])
def test_a_venv_of_an_older_python_is_named_and_not_started(tmp_path, version):
    r = _tree(tmp_path, version)
    assert r.returncode == 1
    assert "python ran" not in r.stdout
    assert f"Python {version}" in r.stderr and "3.12 or newer" in r.stderr and "docs/install.md" in r.stderr


@pytest.mark.parametrize("version", ["3.12", "3.15", None])
def test_a_venv_of_a_python_that_fits_runs_sara(tmp_path, version):
    r = _tree(tmp_path, version)               # None: a venv without a lib/python3.N folder is not judged
    assert r.returncode == 0 and r.stderr == ""
    ran, path = r.stdout.strip().split("\n")
    assert ran == "python ran: -m sara status"
    assert path.removeprefix("path: ").split(":")[0] == f"{os.path.realpath(tmp_path)}/src"     # the package, installed or not (macOS' /private)
