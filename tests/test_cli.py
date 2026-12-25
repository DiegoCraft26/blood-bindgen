import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"
HEADER = """
#define ANSWER 42
#define GREETING "hi"
typedef struct point { int x; unsigned short y; double z[3]; char *label; _Bool shown; _Bool fixed; } point;
enum color { RED, GREEN = 5 };
int move_point(point *p, const char *why, long delta);
point origin(void);
void log_all(const char *fmt, ...);
"""

needs_blood = pytest.mark.skipif(shutil.which("blood") is None, reason="blood is not on PATH")


def cli(*args, env=None, cwd=None):
    r = subprocess.run(
        [sys.executable, "-m", "blood_bindgen", *map(str, args)],
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
        cwd=cwd,
    )
    return r.returncode, json.loads(r.stdout), r  # stdout must be exactly one JSON value


def tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.fixture
def header(tmp_path):
    path = tmp_path / "geo.h"
    path.write_text(HEADER)
    return path


def test_generate_reports_counts_and_writes_the_package(header, tmp_path):
    code, out, _ = cli("generate", header, "--name", "geo", "-o", tmp_path / "out")
    assert code == 0
    assert out == {"ok": True, "functions": 2, "structs": 1, "opaque": 0, "constants": 4, "skipped": {"function": 1}}
    assert set(tree(tmp_path / "out")) == {"package.blood", "report.json", "src/bindings.blood"}
    report = json.loads((tmp_path / "out/report.json").read_text())
    assert report["skipped"] == [{"name": "log_all", "kind": "function", "why": "variadic"}]


def test_relative_header_path(header, tmp_path):
    code, _, _ = cli("generate", "geo.h", "--name", "geo", "-o", "out", cwd=tmp_path)
    assert code == 0


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["generate"],
        ["generate", "missing.h", "--name", "x", "-o", "out"],
        ["generate", "geo.h", "--name", "my-lib", "-o", "out"],
        ["generate", "geo.h", "--name", "fn", "-o", "out"],
        ["generate", "geo.h", "--name", "String", "-o", "out"],
        ["verify", "nowhere"],
        ["nonsense"],
    ],
)
def test_usage_errors_exit_2(args, header, tmp_path):
    code, out, r = cli(*args, cwd=tmp_path)
    assert code == 2
    assert out["ok"] is False
    assert out["error"] and out["fix"] and isinstance(out["details"], list)
    assert r.stderr


def test_invalid_header_exits_2(tmp_path):
    bad = tmp_path / "bad.h"
    bad.write_text("#include <no_such_header.h>\n")
    code, out, _ = cli("generate", bad, "--name", "bad", "-o", tmp_path / "out")
    assert code == 2
    assert out["error"] == "clang could not parse the header"
    assert "-I" in out["fix"]
    assert not (tmp_path / "out").exists()


def test_output_is_deterministic(header, tmp_path):
    for seed in ("1", "2"):
        code, _, _ = cli("generate", header, "--name", "geo", "-o", tmp_path / seed, env={"PYTHONHASHSEED": seed})
        assert code == 0
    assert tree(tmp_path / "1") == tree(tmp_path / "2")


@needs_blood
def test_verify_with_include_and_define(tmp_path):
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc/dep.h").write_text("typedef struct dep { int a; } dep;\n")
    (tmp_path / "top.h").write_text(
        "#include <dep.h>\n#ifndef NEEDED\n#error NEEDED\n#endif\ntypedef struct box { dep d; long n; } box;\n"
    )
    code, _, _ = cli("generate", "top.h", "--name", "top", "-I", "inc", "-D", "NEEDED", "-o", "out", cwd=tmp_path)
    assert code == 0
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["ok"]) == (0, True), out


@needs_blood
@pytest.mark.parametrize(
    "good, bad",
    [
        ("pub y: u16", "pub y: i16"),
        ("pub y: u16", "pub y: u32"),
        ("pub x: i32\n    pub y: u16", "pub y: u16\n    pub x: i32"),
        ("[f64; 3]", "[f64; 2]"),
        ("    pub label: Address\n", ""),
        ("pub shown: bool\n    pub fixed: bool", "pub fixed: bool\n    pub shown: bool"),
        ("delta: std.ffi.CLong) -> i32", "delta: std.ffi.CLong) -> i64"),
        ("delta: std.ffi.CLong)", "delta: i32)"),
        ('"origin"', '"move_point"'),
    ],
    ids=["sign", "width", "order", "array", "missing", "bool", "result", "argument", "symbol"],
)
def test_verify_rejects_a_wrong_binding(good, bad, header, tmp_path):
    cli("generate", header, "--name", "geo", "-o", tmp_path / "out")
    code, out, _ = cli("verify", tmp_path / "out")
    assert (code, out) == (0, {"ok": True, "structs_checked": 1, "functions_checked": 2})
    bindings = tmp_path / "out/src/bindings.blood"
    text = bindings.read_text()
    assert good in text
    bindings.write_text(text.replace(good, bad))
    code, out, _ = cli("verify", tmp_path / "out")
    assert code == 1 and out["details"] and out["fix"]


@needs_blood
@pytest.mark.parametrize(
    "name, header, lib", [("zlib", "zlib.h", "z"), ("sqlite", "sqlite3.h", "sqlite3"), ("zstd", "zstd.h", "zstd")]
)
def test_example_calls_the_library(name, header, lib, tmp_path):
    path = pathlib.Path("/usr/include", header)
    if not path.is_file():
        pytest.skip(f"{path} is not installed")
    code, out, _ = cli("generate", path, "--name", name, "--lib", lib, "-o", tmp_path)
    assert code == 0, out
    shutil.copy(EXAMPLES / f"{name}_tests.blood", tmp_path / "src")
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def generated(source, tmp_path, *args):
    (tmp_path / "case.h").write_text(source)
    code, out, _ = cli("generate", "case.h", "--name", "case", "-o", "out", *args, cwd=tmp_path)
    assert code == 0, out
    report = json.loads((tmp_path / "out/report.json").read_text())
    return (tmp_path / "out/src/bindings.blood").read_text(), {s["name"]: s["why"] for s in report["skipped"]}


def test_omissions_are_reported(tmp_path):
    _, skipped = generated(
        """#include <stdarg.h>
extern int counter;
#define SQUARE(x) ((x) * (x))
union number { int i; float f; };
int print_all(const char *format, va_list args);
int sum(int values[4][4]);
void ok(void);
""",
        tmp_path,
    )
    assert skipped == {
        "counter": "global variable",
        "SQUARE": "function-like macro",
        "number": "union",
        "print_all": "va_list",
        "sum": "array parameter",
    }


@pytest.mark.parametrize(
    "c, blood",
    [
        ("int f(const struct s *a);", "a: Option<s>"),
        ("int f(struct s *a);", "mut a: Option<s>"),
        ("int f(struct s *file, unsigned long offset);", "mut file: Option<s>, offset: std.ffi.CULong"),
        ("int f(void **out, unsigned long size);", "mut out: Option<std.ffi.MutPtr<()>>, size: std.ffi.CULong"),
        ("typedef unsigned long size_t; int f(size_t *used);", "@ptr mut used: [std.ffi.CSize]"),
        ("void f(void (*done)(struct s value));", "done: Option<std.ffi.CFn<fn(move s)>>"),
        ("int f(struct s *items, int count);", "@ptr mut items: [s], count: i32"),
        ("int f(int n, const struct s *items);", "n: i32, @ptr items: Option<[s]>"),
        ("struct s *open(void); void f(struct s *a);", "a: Option<std.ffi.MutPtr<s>>"),
        ("int f(void *out, unsigned long out_size);", "@ptr mut out: [u8], out_size: std.ffi.CULong"),
        ("void f(void *context, int flags);", "context: Option<std.ffi.MutPtr<()>>, flags: i32"),
        ("void *f(void *old, unsigned long size);", "old: Option<std.ffi.MutPtr<()>>, size: std.ffi.CULong"),
        (
            "struct d; int f(const char *text, int length, struct d **out);",
            "text: Option<std.ffi.CStr>, length: i32, mut out: Option<std.ffi.MutPtr<d>>",
        ),
        ("void f(void (*done)(void *context));", "done: Option<std.ffi.CFn<fn(Option<std.ffi.MutPtr<()>>)>>"),
    ],
)
def test_what_a_pointer_means(c, blood, tmp_path):
    text, _ = generated(f"struct s {{ int x; }};\n{c}\n", tmp_path)
    assert f"fn f({blood})" in text


def test_macro_does_not_hide_a_function(tmp_path):
    text, skipped = generated("int next(int x);\n#define next(x) (x)\n", tmp_path)
    assert "fn next(x: i32) -> i32" in text and not skipped


def test_nothing_to_bind_exits_2(header, tmp_path):
    code, out, _ = cli("generate", header, "--name", "geo", "--allow", "nothing*", "-o", tmp_path / "out")
    assert code == 2 and "--allow" in out["fix"]


@needs_blood
def test_enum_constants_fit_enum_parameters(tmp_path):
    text, _ = generated(
        "enum color { RED, BLUE };\nenum level { LOW = -1, HIGH };\n#define FLAG 0x80000000u\n"
        "void paint(enum color c, enum level l, unsigned flags);\n",
        tmp_path,
    )
    assert "pub const RED: u32 = 0" in text and "pub const LOW: i32 = -1" in text
    (tmp_path / "out/src/use.blood").write_text("namespace case\n\nfn use() needs { C } { C.paint(RED, LOW, FLAG) }\n")
    r = subprocess.run(
        ["blood", "check", "--db", tmp_path / ".store"], cwd=tmp_path / "out", capture_output=True, text=True
    )
    assert r.returncode == 0, r.stdout + r.stderr
