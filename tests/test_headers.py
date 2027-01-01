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


def test_noreturn_doc_lines(tmp_path):
    """noreturn, _Noreturn, [[noreturn]] and a macro add a doc line; a return type named NoReturn does not."""
    header = pathlib.Path(__file__).parent / "headers" / "noreturn_doc.h"
    code, out, _ = cli("generate", header, "--name", "case", "--std", "c23", "-o", tmp_path)
    assert code == 0, out
    lines = (tmp_path / "src/bindings.blood").read_text().splitlines()
    for name in ("die", "c11_die", "c23_die", "macro_die"):
        at = lines.index(f'    fn {name}(code: i32) = "{name}"')
        assert lines[at - 1] == "    /// Does not return."
    documented = lines.index('    fn documented_die(code: i32) = "documented_die"')
    assert lines[documented - 2 : documented] == [
        "    /// Already documented.",
        "    /// Does not return.",
    ]
    plain = lines.index('    fn plain(code: i32) = "plain"')
    assert "Does not return" not in lines[plain - 1]
    not_noreturn = lines.index('    fn not_noreturn() -> i32 = "not_noreturn"')
    assert "Does not return" not in lines[not_noreturn - 1]


def test_result_nonnull_doc_lines(tmp_path):
    """returns_nonnull and a top-level _Nonnull add a doc line, but an inner _Nonnull does not."""
    header = pathlib.Path(__file__).parent / "headers" / "result_nonnull_doc.h"
    code, out, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0, out
    lines = (tmp_path / "src/bindings.blood").read_text().splitlines()
    pick = next(i for i, line in enumerate(lines) if "fn pick(" in line)
    assert lines[pick - 2 : pick] == ["    /// Kept above.", "    /// The result is never null."]
    qualified = next(i for i, line in enumerate(lines) if "fn qualified(" in line)
    assert lines[qualified - 1] == "    /// The result is never null."
    inner = next(i for i, line in enumerate(lines) if "fn inner(" in line)
    assert "result is never null" not in lines[inner - 1]
    grouped = next(i for i, line in enumerate(lines) if "fn g(" in line)
    assert "result is never null" not in lines[grouped - 1]


def test_implicit_int_is_skipped_with_its_location(tmp_path):
    header = tmp_path / "implicit.h"
    header.write_text(
        "#include <stdint.h>\nint32_t add(int32_t a, int32_t b);\n\nextern count; int32_t get_count(void);\n"
    )
    code, out, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0, out
    report = json.loads((tmp_path / "report.json").read_text())
    assert [s for s in report["skipped"] if s["name"] == "count"] == [
        {"name": "count", "kind": "variable", "why": "implicit int", "file": str(header), "line": 4}
    ]
    text = (tmp_path / "src/bindings.blood").read_text()
    assert 'fn add(a: i32, b: i32) -> i32 = "add"' in text
    assert 'fn get_count() -> i32 = "get_count"' in text


def test_alias_function_keeps_target_docs(tmp_path):
    header = tmp_path / "alias_doc.h"
    header.write_text("#include <stdint.h>\n/** Doubles x. */\nint32_t twice(int32_t x);\n#define twice_alias twice\n")
    code, out, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0, out
    lines = (tmp_path / "src/bindings.blood").read_text().splitlines()
    at = lines.index('    fn twice_alias(x: i32) -> i32 = "twice"')
    assert lines[at - 2 : at] == ["    /// Doubles x.", "    /// This is another name for twice."]


def test_alias_of_a_wrapped_static_inline_function(tmp_path):
    """--wrap binds a macro alias to the wrapper symbol of the function it names."""
    header = tmp_path / "alias.h"
    header.write_text(
        "#include <stdint.h>\nstatic inline int32_t add1(int32_t x) { return x + 1; }\n#define add_one add1\n"
    )
    code, out, _ = cli("generate", header, "--name", "case", "--wrap", "-o", tmp_path)
    assert code == 0, out
    text = (tmp_path / "src/bindings.blood").read_text()
    assert '    fn add1(x: i32) -> i32 = "case_wrap_add1"' in text
    assert '    fn add_one(x: i32) -> i32 = "case_wrap_add1"' in text
    wrappers = (tmp_path / "native/wrappers.c").read_text()
    assert wrappers.count("case_wrap_add1(") == 1
    report = json.loads((tmp_path / "report.json").read_text())
    assert [s for s in report["skipped"] if s["name"] == "add_one"] == []
