"""Prevent locale-dependent repository text I/O on every supported platform."""

import runpy
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
CHECKER = runpy.run_path(str(Path(__file__).resolve().parents[2] / "tools/check_text_encodings.py"))


def test_first_party_text_io_declares_encoding():
    assert CHECKER["check"](CHECKER["SOURCES"]) == 0


def test_unqualified_text_reads_and_writes_are_rejected(tmp_path, capfd):
    bad = tmp_path / "implicit.py"
    bad.write_text(
        "from pathlib import Path\n"
        "import subprocess as sp\n"
        "def use(folder):\n"
        "    (folder / 'guide.md').read_text()\n"
        "    (folder / 'guide.md').write_text('draft')\n"
        "    folder.joinpath('guide.md').open()\n"
        "    open('guide.md')\n"
        "    sp.run(['example'], text=True)\n"
        "    Path.read_text(folder / 'guide.md')\n"
        "    folder.joinpath('guide.md').read_text(encoding=None)\n",
        encoding="utf-8",
    )
    assert CHECKER["check"]([bad]) == 1
    output = capfd.readouterr().out
    for line in range(4, 11):
        assert f"{bad}:{line}:" in output


def test_explicit_utf8_round_trips_non_ascii_text(tmp_path):
    path = tmp_path / "explicit.py"
    path.write_text(
        "from pathlib import Path\n"
        "guide = Path(__file__).with_suffix('.md')\n"
        "guide.write_text('Policy says “approved”.', encoding='utf-8')\n"
        "result = guide.read_text(encoding='utf-8')\n",
        encoding="utf-8",
    )
    assert CHECKER["check"]([path]) == 0
    assert runpy.run_path(str(path))["result"] == "Policy says “approved”."
    assert path.with_suffix(".md").read_bytes() == b"Policy says \xe2\x80\x9capproved\xe2\x80\x9d."


def test_binary_io_and_unselected_sources_do_not_trigger_the_check(tmp_path):
    owned = tmp_path / "owned"
    owned.mkdir()
    (owned / "binary.py").write_text(
        "from pathlib import Path\n"
        "import io, os, subprocess\n"
        "def load(path, fd):\n"
        "    with open(path, 'rb'), Path(path).open('wb'), os.fdopen(fd, 'rb'):\n"
        "        subprocess.run(['example'], capture_output=True)\n"
        "    io.TextIOWrapper(io.BytesIO(), encoding='ascii')\n",
        encoding="utf-8",
    )
    (tmp_path / "outside.py").write_text("open('example')\n", encoding="utf-8")
    assert CHECKER["check"]([owned]) == 0
