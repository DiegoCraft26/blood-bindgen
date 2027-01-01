"""Every file in tests/headers is one case.

The bindings must pass `verify` and hold the text of its `// has: ...` lines, and exactly the names in its
`// skipped: NAME: WHY` lines must be left out. A `// skipped on x86-64:` or `on apple:` line counts only there.
A `// flags: ...` line adds options to `generate`.
"""

import json
import pathlib
import platform
import re
import sys

import pytest
from test_cli import cli, generated, needs_blood

PLATFORM = "apple" if sys.platform == "darwin" else platform.machine().replace("_", "-")
HEADERS = sorted((pathlib.Path(__file__).parent / "headers").glob("*.h"))


@needs_blood
@pytest.mark.parametrize("header", HEADERS, ids=lambda p: p.stem)
def test_header(header, tmp_path):
    skipped = re.findall(r"^// skipped(?: on ([\w-]+))?: (\w+): (.+)$", header.read_text(), re.M)
    expected = {name: why for on, name, why in skipped if on in ("", PLATFORM)}
    flags = re.findall(r"^// flags: (.+)$", header.read_text(), re.M)
    code, out, _ = cli("generate", header, "--name", "case", "-o", tmp_path, *" ".join(flags).split())
    assert code == 0, out
    report = json.loads((tmp_path / "report.json").read_text())
    assert {s["name"]: s["why"] for s in report["skipped"]} == expected
    bindings = (tmp_path / "src/bindings.blood").read_text()
    text = re.sub(r"(?m)^ *///.*", "", bindings)  # a has: comment may itself become a doc there
    for line in re.findall(r"^// has: (.+)$", header.read_text(), re.M):
        if line.startswith("///"):
            assert line in {s.lstrip() for s in bindings.splitlines()}
        else:
            assert line in text
    code, out, _ = cli("verify", tmp_path)
    assert code == 0, out


@needs_blood
def test_header_that_is_not_utf8(tmp_path):
    header = tmp_path / "latin1.h"
    header.write_bytes(
        b'#define ONE 1 /* \xa3 */\n#define POUND "\xa3"\nstatic inline const char *currency(void) { return "\xa3"; }\n'
    )
    code, out, _ = cli("generate", header, "--name", "case", "--wrap", "-o", tmp_path)
    assert code == 0, out
    assert out["skipped"] == {"macro": 1}
    code, out, _ = cli("verify", tmp_path)
    assert code == 0, out


def test_enum_parameter_doc_lines(tmp_path):
    """Enum-typed parameters get a doc line naming their enum; other parameters do not."""
    header = pathlib.Path(__file__).parent / "headers" / "enum_parameter_doc.h"
    code, out, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0, out
    bindings = (tmp_path / "src/bindings.blood").read_text()
    lines = bindings.splitlines()
    stripped = {line.lstrip() for line in lines}
    for line in ("/// `c` is an `enum color`.", "/// `t` is an `enum color`.", "/// `a` is an `enum anon_t`."):
        assert line in stripped
    assert '    fn paint(c: u32) -> i32 = "paint"' in lines
    assert '    fn paint_typedef(t: u32) -> i32 = "paint_typedef"' in lines
    assert '    fn paint_anon(a: u32) -> i32 = "paint_anon"' in lines
    count = lines.index('    fn paint_count(n: i32) -> i32 = "paint_count"')
    assert "enum" not in lines[count - 1]


def test_array_parameter_docs_claim_nothing_else(tmp_path):
    text, _ = generated((pathlib.Path(__file__).parent / "headers/array_parameter_doc.h").read_text(), tmp_path)
    assert text.count("C declares") == 3 and text.count("at least") == 2


def test_result_must_use_doc_lines(tmp_path):
    """warn_unused_result and C23 nodiscard add a doc line, keeping existing comments above it."""
    header = pathlib.Path(__file__).parent / "headers" / "result_must_use_doc.h"
    code, out, _ = cli("generate", header, "--name", "case", "--std", "c23", "-o", tmp_path)
    assert code == 0, out
    lines = (tmp_path / "src/bindings.blood").read_text().splitlines()
    for line in (
        "/// The result must be used.",
        "/// The result must be used: must check.",
        "/// The result must be used: leaks.",
    ):
        assert line in {s.lstrip() for s in lines}
    documented = lines.index('    fn nd_documented() -> i32 = "nd_documented"')
    assert lines[documented - 2 : documented] == [
        "    /// Already documented.",
        "    /// The result must be used.",
    ]
    plain = lines.index('    fn plain() -> i32 = "plain"')
    assert "result must be used" not in lines[plain - 1]



def test_result_never_null_doc_lines(tmp_path):
    """returns_nonnull and _Nonnull results add a doc line, keeping comments above it."""
    header = pathlib.Path(__file__).parent / "headers" / "result_never_null_doc.h"
    code, out, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0, out
    lines = (tmp_path / "src/bindings.blood").read_text().splitlines()
    stripped = {s.lstrip() for s in lines}
    assert "/// The result is never null." in stripped
    pick = lines.index('    fn pick(@ptr mut q: [i32]) -> Option<std.ffi.MutPtr<i32>> = "pick"')
    assert lines[pick - 1] == "    /// The result is never null."
    marked = lines.index('    fn marked(@ptr mut q: [i32]) -> Option<std.ffi.MutPtr<i32>> = "marked"')
    assert lines[marked - 1] == "    /// The result is never null."
    documented = lines.index('    fn documented(@ptr mut q: [i32]) -> Option<std.ffi.MutPtr<i32>> = "documented"')
    assert lines[documented - 2 : documented] == [
        "    /// Already documented.",
        "    /// The result is never null.",
    ]
    plain = lines.index('    fn plain(@ptr mut q: [i32]) -> Option<std.ffi.MutPtr<i32>> = "plain"')
    assert "result is never null" not in lines[plain - 1]

def test_nonnull_parameter_doc_lines(tmp_path):
    """nonnull, nonnull(1, 3) and _Nonnull add doc lines without changing the signature."""
    header = pathlib.Path(__file__).parent / "headers" / "nonnull_parameter_doc.h"
    code, out, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0, out
    lines = (tmp_path / "src/bindings.blood").read_text().splitlines()
    stripped = {s.lstrip() for s in lines}
    for line in (
        "/// `a` must not be null.",
        "/// `b` must not be null.",
        "/// `c` must not be null.",
        "/// `p` must not be null.",
    ):
        assert line in stripped
    nn = lines.index('    fn nn(@ptr a: Option<[i32]>, @ptr b: Option<[i32]>) -> i32 = "nn"')
    assert lines[nn - 2 : nn] == ["    /// `a` must not be null.", "    /// `b` must not be null."]
    some = lines.index(
        "    fn nn_some(@ptr a: Option<[i32]>, flag: i32, @ptr b: Option<[i32]>, "
        '@ptr c: Option<[i32]>) -> i32 = "nn_some"'
    )
    assert lines[some - 2 : some] == ["    /// `a` must not be null.", "    /// `c` must not be null."]
    under = lines.index('    fn nn_underscore(@ptr p: Option<[i32]>, @ptr q: Option<[i32]>) -> i32 = "nn_underscore"')
    assert lines[under - 1] == "    /// `p` must not be null."
    plain = lines.index('    fn nn_plain(@ptr a: Option<[i32]>) -> i32 = "nn_plain"')
    assert "must not be null" not in lines[plain - 1]
