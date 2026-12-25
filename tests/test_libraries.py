"""Generates and verifies every library in libraries.txt whose header is installed."""

import pathlib
import shlex

import pytest
from test_cli import cli, needs_blood

LINES = [
    line
    for line in pathlib.Path(__file__).with_name("libraries.txt").read_text().splitlines()
    if not line.startswith("#")
]

INCLUDE = ("/usr/include", "/usr/include/x86_64-linux-gnu")


@needs_blood
@pytest.mark.parametrize("line", LINES, ids=lambda line: line.split()[0])
def test_library(line, tmp_path):
    name, header, *options = shlex.split(line)
    path = next((p for p in (pathlib.Path(d, header) for d in INCLUDE) if p.is_file()), None)
    if not path:
        pytest.skip(f"{header} is not installed")
    code, out, _ = cli("generate", path, "--name", f"lib_{name}", *options, "-o", tmp_path)
    assert code == 0, out
    code, out, _ = cli("verify", tmp_path)
    assert code == 0, out
