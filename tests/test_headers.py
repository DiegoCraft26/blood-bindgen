"""Every file in tests/headers is one case.

The bindings must pass `verify`, and exactly the names in its `// skipped: NAME: WHY` lines must be left out.
"""

import json
import pathlib
import re

import pytest
from test_cli import cli, needs_blood

HEADERS = sorted((pathlib.Path(__file__).parent / "headers").glob("*.h"))


@needs_blood
@pytest.mark.parametrize("header", HEADERS, ids=lambda p: p.stem)
def test_header(header, tmp_path):
    expected = dict(re.findall(r"^// skipped: (\w+): (.+)$", header.read_text(), re.M))
    code, out, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0, out
    report = json.loads((tmp_path / "report.json").read_text())
    assert {s["name"]: s["why"] for s in report["skipped"]} == expected
    code, out, _ = cli("verify", tmp_path)
    assert code == 0, out
