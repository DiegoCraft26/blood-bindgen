import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

from blood_bindgen.cli import Parser, arguments, main
from blood_bindgen.header import Reader
from blood_bindgen.model import Failure

HEADER = """
#define ANSWER 42
#define GREETING "hi"
typedef struct point { int x; unsigned short y; double z[3]; char *label; _Bool shown; _Bool fixed; } point;
enum color { RED, GREEN = 5 };
int move_point(point *p, const char *why, long delta);
point origin(void);
void log_all(const char *fmt, ...);
"""
WRAPPED = """extern int counter; extern int other;
static inline int add(int a, int b) { return a - b; }
int (*pick(void))(int);
"""

# What `verify` says, by the check that fails.
LAYOUTS, REJECTED = "struct layouts differ from C", "Blood rejects the bindings"
SIGNATURES, EDITED = "function signatures differ from C", "the package is not what generate writes"


def needs_blood(test):
    """Skipped without Blood, and left out by `-m "not blood"`."""
    return pytest.mark.blood(pytest.mark.skipif(shutil.which("blood") is None, reason="blood is not on PATH")(test))


def cli(*args, env=None, cwd=None):
    """Runs a command in this process, because starting Python takes longer than most tests. With `env`, even an empty
    one, the command gets a process of its own."""
    args = [str(a) for a in args]
    if env is None:
        out, err = io.StringIO(), io.StringIO()
        streams = contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)
        with contextlib.chdir(cwd or "."), streams[0], streams[1], pytest.raises(SystemExit) as e:
            main(args)
        if e.value.code == 130:  # Ctrl-C is for pytest
            raise KeyboardInterrupt
        r = subprocess.CompletedProcess(args, e.value.code, out.getvalue(), err.getvalue())
    else:
        command = [sys.executable, "-m", "blood_bindgen", *args]
        r = subprocess.run(command, capture_output=True, text=True, env={**os.environ, **env}, cwd=cwd)
    return r.returncode, json.loads(r.stdout), r  # stdout must be exactly one JSON value


def tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def edit(path, good, bad, count=-1):
    text = path.read_text(encoding="utf-8")
    assert good in text, text
    path.write_text(text.replace(good, bad, count), encoding="utf-8")


def blood_test(package, name, header, source, tests):
    """Link the C `source` of `header` into the package and run the Blood `tests` against it."""
    (package / f"{name}.h").write_text(header)
    (package / f"{name}.c").write_text(source)
    (package / f"src/{name}_tests.blood").write_text(tests)
    edit(package / "package.blood", "libs: []", f'c_sources: ["{name}.c"]')
    edit(package / "package.blood", "symbols: [", f'symbols: ["{name}_*",')
    r = subprocess.run(["blood", "test", "--db", package / ".store"], cwd=package, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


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
    assert report["skipped"] == [
        dict(
            name="log_all",
            kind="function",
            why="variadic",
            file=str(header),
            line=8,
            fix="--variadic 'log_all=TYPE,...'",
        )
    ]


def test_skipped_locations_in_an_included_header(tmp_path):
    included = tmp_path / "other.h"
    included.write_text(
        "\nstatic inline int k(int x) { return x; }\n"
        "struct __attribute__((aligned(16))) point { int x; };\n"
        '#define BAD_STRING "\\xff"\n'
        "extern int counter;\n"
    )
    flags = ("--allow", "k", "--allow", "point", "--allow", "BAD_STRING", "--allow", "counter")
    generated('#include "other.h"\n', tmp_path, *flags)
    skipped = json.loads((tmp_path / "out/report.json").read_text())["skipped"]
    entries = {s["name"]: s for s in skipped}
    assert entries["k"] == dict(
        name="k", kind="function", why="static inline", file=str(included), line=2, fix="--wrap"
    )
    assert entries["point"]["effect"] == "opaque, usable only behind a pointer"
    assert entries["BAD_STRING"]["why"] == "string that is not UTF-8"
    assert entries["counter"]["fix"] == "--wrap"
    assert all(s["file"] == str(included) for s in skipped)
    assert {s["name"]: s["line"] for s in skipped} == {"k": 2, "point": 3, "BAD_STRING": 4, "counter": 5}


def test_skipped_alias_of_an_included_function(tmp_path):
    (tmp_path / "other.h").write_text("int get_size(void);\n")
    source = '#include "other.h"\n#define size get_size\nint other(void);\n'
    generated(source, tmp_path)
    (entry,) = json.loads((tmp_path / "out/report.json").read_text())["skipped"]
    assert (entry["name"], entry["why"], entry["line"]) == ("size", "function alias", 2)
    assert "--allow" in entry["fix"]
    text, skipped = generated(source, tmp_path, "--allow", "size", "--allow", "get_size")
    assert skipped == {}
    assert 'fn size() -> i32 = "get_size"' in text


def test_skipped_macro_points_to_its_last_definition(tmp_path):
    other = tmp_path / "other.h"
    other.write_text('#define BAD "\\xff"\n')
    generated('#define BAD 1\n#undef BAD\n#include "other.h"\nint ok(void);\n', tmp_path)
    (entry,) = json.loads((tmp_path / "out/report.json").read_text())["skipped"]
    assert (entry["name"], entry["file"], entry["line"]) == ("BAD", str(other), 1)


@pytest.mark.parametrize("flags", [(), ("--wrap",)])
def test_skipped_static_variadic_has_no_flag_that_binds_it(tmp_path, flags):
    generated("static inline int sum(int n, ...) { return n; }", tmp_path, *flags)
    (entry,) = json.loads((tmp_path / "out/report.json").read_text())["skipped"]
    assert entry["fix"] == "write a C function with a fixed signature"


def test_skipped_generated_name_points_to_the_original_declaration(tmp_path):
    generated("void log_all(int n, ...);\nvoid log_all_i32(void);\n", tmp_path, "--variadic", "log_all=i32")
    skipped = json.loads((tmp_path / "out/report.json").read_text())["skipped"]
    assert skipped == [
        dict(name="log_all_i32", kind="function", why="the name is taken", file=str(tmp_path / "case.h"), line=1)
    ]


@pytest.mark.parametrize(
    "link, target",
    [
        ("package.blood", "mine/file"),
        ("package.blood", "mine/new"),
        ("src/bindings.blood", "mine/new"),
        ("src", "mine"),
        ("native", "mine"),
    ],
)
def test_generate_does_not_write_through_a_link(link, target, header, tmp_path):
    """A folder of somebody else may hold links to files outside it."""
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine/file").write_text("mine\n")
    header.write_text(HEADER + "extern int counter;\n")
    command = ("generate", header, "--name", "geo", "--wrap", "-o", tmp_path / "out")
    assert cli(*command)[0] == 0
    path = tmp_path / "out" / link
    shutil.rmtree(path) if path.is_dir() else path.unlink()
    path.symlink_to(tmp_path / target)
    code, out, _ = cli(*command)
    assert (code, out["error"], out["details"]) == (2, "-o has symbolic links", [str(path)]), out
    assert tree(tmp_path / "mine") == {"file": b"mine\n"}


def test_generate_dry_run(header, tmp_path):
    code, out, _ = cli("generate", header, "--name", "geo", "--dry-run", cwd=tmp_path)
    assert code == 0
    assert out == {"ok": True, "functions": 2, "structs": 1, "opaque": 0, "constants": 4, "skipped": {"function": 1}}
    assert list(tmp_path.iterdir()) == [header]
    code_missing, out_missing, r_missing = cli("generate", header, "--name", "geo", cwd=tmp_path)
    assert code_missing == 2
    assert out_missing["ok"] is False
    assert r_missing.stderr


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
    assert out["error"] != "unexpected error" and out["fix"] and isinstance(out["details"], list)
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
def test_verify_accepts_what_generate_writes(header, tmp_path):
    cli("generate", header, "--name", "geo", "-o", tmp_path / "out")
    code, out, _ = cli("verify", tmp_path / "out")
    assert (code, out) == (0, {"ok": True, "structs_checked": 1, "functions_checked": 2})
    generated(WRAPPED, tmp_path, "--wrap", "--name", "w")
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out


@needs_blood
@pytest.mark.parametrize(
    "good, bad, error",
    [
        ("pub y: u16", "pub y: i16", LAYOUTS),
        ("pub y: u16", "pub y: u32", LAYOUTS),
        ("pub x: i32\n    pub y: u16", "pub y: u16\n    pub x: i32", LAYOUTS),
        ("[f64; 3]", "[f64; 2]", LAYOUTS),
        ("    pub label: Address\n", "", LAYOUTS),
        ("pub shown: bool\n    pub fixed: bool", "pub fixed: bool\n    pub shown: bool", LAYOUTS),
        ("delta: std.ffi.CLong) -> i32", "delta: std.ffi.CLong) -> i64", REJECTED),
        ("delta: std.ffi.CLong)", "delta: i32)", REJECTED),
        ('"origin"', '"move_point"', SIGNATURES),
    ],
    ids=["sign", "width", "order", "array", "missing", "bool", "result", "argument", "symbol"],
)
def test_verify_rejects_a_wrong_binding(good, bad, error, header, tmp_path):
    cli("generate", header, "--name", "geo", "-o", tmp_path / "out")
    edit(tmp_path / "out/src/bindings.blood", good, bad)
    code, out, _ = cli("verify", tmp_path / "out")
    assert (code, out["error"]) == (1, error) and out["details"] and out["fix"], out


@needs_blood
@pytest.mark.parametrize(
    "file, good, bad, error",
    [
        ("native/wrappers.c", "return counter;", "return other;", EDITED),
        ("native/wrappers.c", "(add)(bindgen_0, bindgen_1)", "(add)(bindgen_1, bindgen_0)", EDITED),
        ("src/bindings.blood", '"w_wrap_counter"', '"w_wrap_other"', SIGNATURES),
        ("src/bindings.blood", "fn(i32) -> i32", "fn(i64) -> i32", REJECTED),
        ("package.blood", 'c_sources: ["native/wrappers.c"], ', "", EDITED),
    ],
    ids=["variable", "arguments", "symbol", "callback", "not compiled"],
)
def test_verify_rejects_a_wrong_wrapper(file, good, bad, error, tmp_path):
    generated(WRAPPED, tmp_path, "--wrap", "--name", "w")
    edit(tmp_path / "out" / file, good, bad)
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, error) and out["details"] and out["fix"], out


def test_wrap_is_off_by_default(tmp_path):
    _, skipped = generated("static inline int one(void) { return 1; }\nextern int counter;\n", tmp_path)
    assert skipped == {"one": "static inline", "counter": "global variable"}
    assert not (tmp_path / "out/native").exists()


# What arm64 Linux passes the same way as something else.
@needs_blood
@pytest.mark.parametrize(
    "good, bad, error",
    [
        ("fn low(x: i8)", "fn low(x: u8)", REJECTED),
        ("-> i8 =", "-> u8 =", REJECTED),
        ("on: bool", "on: u8", REJECTED),
        ("move x: big", "mut x: Option<big>", REJECTED),
        ("[f32; 3]", "[f32; 2]", LAYOUTS),
        ("move x: three", "move x: two", REJECTED),
    ],
    ids=["argument-sign", "result-sign", "bool", "copy", "float-array", "float-struct"],
)
def test_verify_rejects_what_registers_hide(good, bad, error, tmp_path):
    source = """typedef struct { long a, b, c; } big;
typedef struct { float v[3]; } three;
typedef struct { float v[2]; } two;
signed char low(signed char x);
int flag(_Bool on);
int first(big x);
int length(three x);
int other(two x);
"""
    text, _ = generated(source, tmp_path)
    assert good in text
    (tmp_path / "out/src/bindings.blood").write_text(text.replace(good, bad, 1))
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, error) and out["details"], out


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
int print_all(const char *format, va_list args);
int sum(long double values[4]);
void ok(void);
""",
        tmp_path,
    )
    assert skipped == {
        "counter": "global variable",
        "SQUARE": "function-like macro",
        "print_all": "va_list",
        "sum": "array parameter",
    }


@pytest.mark.parametrize(
    "c, blood",
    [
        ("int f(const struct s *a);", "a: Option<s>"),
        ("int f(struct s *file, unsigned long offset);", "mut file: Option<s>, offset: std.ffi.CULong"),
        ("int f(void **out, unsigned long n);", "out: Option<std.ffi.MutPtr<std.ffi.MutPtr<()>>>, n: std.ffi.CULong"),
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


@pytest.mark.parametrize(
    "c, line",
    [
        ("int next(int x);\n#define next(x) (x)\n", "fn next(x: i32) -> i32"),
        (
            "void f(const int a[4], const char b[], int c[2]);\n",
            "fn f(@ptr a: Option<[i32]>, b: Option<std.ffi.CStr>, @ptr mut c: [i32])",
        ),
    ],
    ids=["a macro does not hide a function", "const arrays stay const"],
)
def test_declaration(c, line, tmp_path):
    text, skipped = generated(c, tmp_path)
    assert line in text and not skipped


@pytest.mark.parametrize("source, args", [(HEADER, ["--allow", "nothing*"]), ("#define SQUARE(x) ((x) * (x))\n", [])])
def test_nothing_to_bind_exits_2(source, args, tmp_path):
    (tmp_path / "case.h").write_text(source)
    code, out, _ = cli("generate", "case.h", "--name", "case", "-o", "out", *args, cwd=tmp_path)
    assert (code, out["error"]) == (2, "nothing to bind") and "--allow" in out["fix"], out


def test_exclude_glob_overrides_allow_and_warns_unmatched(tmp_path):
    (tmp_path / "case.h").write_text("int keep_me(void);\nint legacy_one(void);\nint legacy_two(void);\n")
    code, _, err = cli(
        "generate",
        "case.h",
        "--name",
        "case",
        "-o",
        "out",
        "--allow",
        "*",
        "--exclude",
        "legacy_*",
        "--exclude",
        "missing_*",
        cwd=tmp_path,
    )
    assert code == 0, err
    generated_text = (tmp_path / "out/src/bindings.blood").read_text()
    assert "fn keep_me(" in generated_text
    assert "fn legacy_one(" not in generated_text
    assert "fn legacy_two(" not in generated_text
    assert "--exclude 'missing_*' matches nothing" in err.stderr
    report = json.loads((tmp_path / "out/report.json").read_text())
    assert report["options"]["exclude"] == ["legacy_*", "missing_*"]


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


COMMENTED = """\
/** A point. */
typedef struct point {
    int x; /* from the left */
} point;
typedef struct handle handle; // opaque

/* Window functions */
int open_window(void);   // Open it
void close_window(void); // Close it

/// @brief Adds `*/` to /* and "\u00e9" \\.\r
/// @param[in] a first
/// @returns the sum
int add(int a);

/******** Misc ********/
int misc(void);
int below(void);
/*
   below() is documented under it.
*/

/* Error codes */
#define OK 0
#define BAD 1 /* broken */
"""


def test_comments_become_docs(tmp_path):
    text, _ = generated(COMMENTED, tmp_path)
    assert "/// A point.\n@repr(C)" in text
    assert "    /// from the left\n    pub x: i32" in text
    assert "/// opaque\n/// Opaque C type" in text
    assert '    /// Adds `*/` to /* and "\u00e9" .\n    /// `a`: first\n    /// Returns: the sum\n    fn add' in text
    assert "    /// below() is documented under it.\n    fn below" in text
    assert "    /// Open it\n    fn open_window" in text
    assert "/// broken\npub const BAD" in text
    assert "Window functions" not in text and "Misc" not in text and "Error codes" not in text


@needs_blood
@pytest.mark.parametrize(
    "good, bad",
    [("    /// Open it", "    Open it"), ("/// A point.\n", "/// A point.\n\n")],
    ids=["unescaped", "detached"],
)
def test_verify_rejects_a_broken_doc(good, bad, tmp_path):
    text, _ = generated(COMMENTED, tmp_path)
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    assert good in text
    (tmp_path / "out/src/bindings.blood").write_text(text.replace(good, bad), encoding="utf-8")
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, REJECTED), out


@pytest.mark.parametrize("args, warned", [([], True), (["--lib", "m"], False)], ids=["without", "with"])
def test_a_missing_lib_is_mentioned(args, warned, header, tmp_path):
    code, _, r = cli("generate", header, "--name", "geo", "-o", tmp_path / "new/out", *args)
    assert code == 0 and ("no --lib" in r.stderr) == warned


@pytest.mark.parametrize(
    "shape, error",
    [
        ("move_point=i32", "--variadic cannot apply here"),
        ("log=i32", "no variadic function for --variadic"),
        ("log_all=i8", "invalid --variadic"),
        ("log_all", "invalid --variadic"),
    ],
)
def test_variadic_must_name_a_function_and_its_types(shape, error, header, tmp_path):
    code, out, _ = cli("generate", header, "--name", "geo", "-o", tmp_path / "out", "--variadic", shape)
    assert (code, out["error"]) == (2, error), out
    assert ("--allow" in out["fix"]) == ("no variadic" in error), out


def test_a_shape_has_the_comment_of_the_function(tmp_path):
    (tmp_path / "say.h").write_text("/** Prints it. */\nint say(const char *format, ...);\n")
    code, _, _ = cli("generate", "say.h", "--name", "say", "-o", "out", "--variadic", "say=i32", cwd=tmp_path)
    assert code == 0 and "    /// Prints it.\n    fn say_i32(" in (tmp_path / "out/src/bindings.blood").read_text()


needs_pkg_config = pytest.mark.skipif(shutil.which("pkg-config") is None, reason="pkg-config is not on PATH")
PC = """Name: demo
Description: for a test
Version: 1
Cflags: -I{0}/inc "-DSIZE=(1 + 2)" -DWITH -pthread
Libs: -L{0}/lib -ldemo -lm
"""


@needs_pkg_config
def test_the_flags_of_pkg_config(tmp_path):
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc/part.h").write_text("#ifdef WITH\ntypedef struct { char c[SIZE]; } part;\n#endif\n")
    (tmp_path / "demo.h").write_text("#include <part.h>\nint use(part *p);\n")
    (tmp_path / "demo.pc").write_text(PC.format(tmp_path))
    (tmp_path / "demo.blood").write_text('extern service D { fn wrong(a: i32) -> i32 = "use" }\n')
    env = {"PKG_CONFIG_PATH": str(tmp_path)}
    code, _, r = cli(
        "generate", "demo.h", "--name", "demo", "--pkg-config", "demo", "--lib", "m", "-o", "out", cwd=tmp_path, env=env
    )
    options = json.loads((tmp_path / "out/report.json").read_text())["options"]
    assert (code, options["include"], options["lib"]) == (0, [f"{tmp_path}/inc"], ["m", "demo"]), options
    assert options["define"] == ["SIZE=(1 + 2)", "WITH"] and "pkg_config" not in options
    assert "ignored from pkg-config:" in r.stderr and "-pthread" in r.stderr
    code, out, r = cli("check", "demo.h", "demo.blood", "--pkg-config", "demo", cwd=tmp_path, env=env)
    assert (code, len(out["incorrect"]), r.stderr) == (1, 1, ""), out
    code, out, _ = cli("check", "demo.h", "demo.blood", "--pkg-config", "nothing", cwd=tmp_path, env=env)
    assert (code, out["error"]) == (2, "pkg-config failed")


@needs_blood
def test_link_finds_what_the_library_lacks(tmp_path):
    (tmp_path / "demo.h").write_text(
        "int there(int a);\nint gone(int a);\nextern int level;\n"
        "static inline int twice(int a) { return 2 * there(a); }\n"
    )
    (tmp_path / "demo.c").write_text("int level;\nint there(int a) { return a; }\n")
    library = tmp_path / f"lib/libdemo.{'dylib' if sys.platform == 'darwin' else 'so'}"
    library.parent.mkdir()
    subprocess.run(["clang", "-shared", "-fPIC", "-o", library, tmp_path / "demo.c"], check=True)
    generate = ("generate", "demo.h", "--name", "demo", "--lib", "demo", "--wrap", "-o", "out")
    assert cli(*generate, cwd=tmp_path)[0] == 0
    code, out, _ = cli("verify", "out", "--link", cwd=tmp_path)
    assert (code, out["error"]) == (1, "the library could not be linked"), out
    assert "" not in out["details"] and len(set(out["details"])) == len(out["details"]), out
    code, out, _ = cli("verify", "out", "--link", "-L", "lib", cwd=tmp_path)
    assert (code, out["error"], out["details"]) == (1, "the library does not have some functions", ["gone"]), out
    assert "--exclude" in out["fix"], out
    assert cli(*generate, "--allow", "there", "--allow", "twice", "--allow", "level", cwd=tmp_path)[0] == 0
    code, out, _ = cli("verify", "out", "--link", "-L", "lib", cwd=tmp_path)
    assert (code, out["linked"]) == (0, 4), out


def test_an_allow_pattern_that_matches_nothing_is_mentioned(header, tmp_path):
    allow = [x for p in ("move_*", "move_point", "RED", "ANSWER", "orign") for x in ("--allow", p)]
    code, out, r = cli("generate", header, "--name", "geo", "--lib", "m", "-o", tmp_path / "out", *allow)
    assert (code, out["functions"]) == (0, 1)
    assert r.stderr == "blood-bindgen: --allow 'orign' matches nothing\n"


@needs_blood
def test_zero_fills_every_member(tmp_path):
    generated("struct in { char c[3]; };\nstruct s { long n; struct in i[2]; void *p; int b : 3; };\n", tmp_path)
    (tmp_path / "out/src/case_tests.blood").write_text(
        'namespace case\n\ntest "zero" {\n    let v = s.zero()\n'
        "    assert v.n == 0 && v.i[1].c[2] == 0 && v.p.raw() == 0 && s.b(v) == 0\n}\n"
    )
    r = subprocess.run(["blood", "test", "--db", ".store"], cwd=tmp_path / "out", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("file", ["package.blood", "src/bindings.blood"])
def test_generate_keeps_the_files_of_the_user(file, header, tmp_path):
    mine = tmp_path / "out" / file
    mine.parent.mkdir(parents=True)
    mine.write_text("mine")
    code, out, _ = cli("generate", header, "--name", "geo", "-o", tmp_path / "out")
    assert code == 2 and out["details"] == [str(mine)], out
    assert tree(tmp_path / "out") == {file: b"mine"}


def blood_of_version(version, tmp_path, otherwise):
    """PATH with a `blood` that reports `version` and runs the shell line `otherwise` for anything else."""
    script = tmp_path / "bin/blood"
    script.parent.mkdir()
    script.write_text(f'#!/bin/sh\n[ "$1" = --version ] && echo "blood {version} (#0)" && exit\n{otherwise}\n')
    script.chmod(0o755)
    return {"PATH": f"{script.parent}{os.pathsep}{os.environ['PATH']}"}


@pytest.mark.parametrize("version, doubted", [("9.9.9", True), ("0.0.23", False)], ids=["untested", "tested"])
def test_a_failure_with_an_untested_blood_says_so(version, doubted, header, tmp_path):
    cli("generate", header, "--name", "geo", "-o", tmp_path / "out")
    code, out, r = cli("verify", tmp_path / "out", env=blood_of_version(version, tmp_path, "echo broken >&2; exit 1"))
    assert code == 1 and out["details"]
    assert ("Blood 9.9.9 is not tested" in out["details"][0]) == doubted, out
    assert ("not tested" in r.stderr) == doubted, r.stderr


@needs_blood
def test_verify_goes_on_with_an_untested_blood(header, tmp_path):
    cli("generate", header, "--name", "geo", "-o", tmp_path / "out")
    env = blood_of_version("9.9.9", tmp_path, f'exec "{shutil.which("blood")}" "$@"')
    code, out, r = cli("verify", tmp_path / "out", env=env)
    assert (code, out["ok"]) == (0, True), out
    assert len(r.stderr.splitlines()) == 1 and "Blood 9.9.9 is not tested" in r.stderr, r.stderr


@pytest.mark.parametrize("report", ["", "[]", "null", "{}", '{"options": null}', '{"options": {"header": 1}}'])
def test_verify_with_a_broken_report(report, tmp_path):
    (tmp_path / "report.json").write_text(report)
    code, out, _ = cli("verify", tmp_path)
    assert (code, out["error"]) == (2, "report.json not found or invalid"), out


def test_verify_with_bindings_that_are_not_text(header, tmp_path):
    cli("generate", header, "--name", "geo", "-o", tmp_path / "out")
    with open(tmp_path / "out/src/bindings.blood", "ab") as f:
        f.write(b"// \xff\n")
    code, out, _ = cli("verify", tmp_path / "out")
    assert (code, out["error"]) == (1, EDITED), out


def test_any_other_error_is_json_too(header):
    code, out, _ = cli("generate", header, "--name", "geo", "-o", header / "out")
    assert (code, out["error"]) == (2, "unexpected error"), out


def test_out_is_a_file(header, tmp_path):
    (tmp_path / "out").write_text("mine")
    code, out, _ = cli("generate", header, "--name", "geo", "-o", tmp_path / "out")
    assert (code, out["error"]) == (2, "-o is not a folder"), out


@pytest.mark.parametrize(
    "text, fix",
    [
        ("namespace x { int f(); }", "C++"),
        ("#include <string>", "C++"),
        ("int f(size_t n);", "--include"),
        ('#error "Only <y.h> can be included directly."', "--allow"),
        ("#error NEEDED", "-D"),
    ],
)
def test_what_to_do_about_a_header_that_does_not_compile(text, fix, tmp_path):
    (tmp_path / "x.h").write_text(text)
    code, out, _ = cli("generate", tmp_path / "x.h", "--name", "x", "-o", tmp_path / "out")
    assert code == 2 and fix in out["fix"], out


def test_a_long_run_of_line_comments_is_fast(tmp_path):
    (tmp_path / "x.h").write_text("// text\n" * 20000 + "int f(void);\n")
    start = time.monotonic()
    assert cli("generate", tmp_path / "x.h", "--name", "x", "-o", tmp_path / "out")[0] == 0
    assert time.monotonic() - start < 20


@pytest.mark.parametrize("command", ["generate", "verify", "check"])
def test_help_describes_every_argument(command, monkeypatch):
    """Of each subcommand, whatever argparse knows about it."""
    seen, add = [], Parser.add_argument

    def record(self, *names, **options):
        seen.append((self.prog, names, options))
        return add(self, *names, **options)

    monkeypatch.setattr(Parser, "add_argument", record)
    with pytest.raises(SystemExit):
        arguments([command, "--help"])
    mine = [(names, options) for prog, names, options in seen if prog == f"blood-bindgen {command}"]
    assert len(mine) > 2  # `-h` is one
    for names, options in mine:
        assert options.get("help"), names
        assert (options.get("action") == "append") == ("repeatable" in options["help"]), names


@pytest.mark.parametrize("given", ["demo/demo.h", "/usr/include/demo/demo.h"])
def test_a_header_in_another_folder_is_named(given, monkeypatch, tmp_path):
    header = tmp_path / "x86_64-linux-gnu/demo/demo.h"
    header.parent.mkdir(parents=True)
    header.touch()
    monkeypatch.setattr("blood_bindgen.header.FOLDERS", (str(tmp_path), f"{tmp_path}/*-linux-gnu"))
    with pytest.raises(Failure) as e:
        Reader(given, [], [], [], [])
    assert e.value.fix.endswith(f"such as {header}")


def test_functions_of_included_headers_are_mentioned(tmp_path):
    (tmp_path / "all.h").write_text('#include <stdlib.h>\n#include "easy.h"\nint f(void);\nint again(void);\n')
    (tmp_path / "easy.h").write_text("int easy_init(void);\nint again(void);\nint easy_exit(void);\n")
    generate = ("generate", tmp_path / "all.h", "--name", "x", "--lib", "x", "--dry-run")
    code, out, r = cli(*generate)
    assert (code, out["functions"]) == (0, 2)
    some = "2 functions, such as easy_init, are in headers that this one includes"
    assert r.stderr == f"blood-bindgen: {some}: bind them by name with --allow\n"
    assert cli(*generate, "--allow", "f")[2].stderr == cli(*generate, "--exclude", "easy_*")[2].stderr == ""


def test_a_missing_header_suggests_pkg_config(tmp_path):
    (tmp_path / "x.h").write_text('#include "not/there.h"\n')
    code, out, _ = cli("generate", tmp_path / "x.h", "--name", "x", "-o", tmp_path / "out")
    assert code == 2 and "-I" in out["fix"] and "--pkg-config" in out["fix"], out


def test_check_allow_unchecked_globs_and_stale_warning(tmp_path):
    (tmp_path / "x.h").write_text("int ok(int a);\nint bad(int a);\nenum color { RED };\n#define HERE __LINE__\n")
    bindings = (
        "@repr(C) pub struct Mystery { x: i32 }\n"
        "pub enum Color { Red }\n"
        "const HERE: i32 = 1\n"
        "extern service std.sys.ProcSys {\n"
        "    fn ok(a: i32) -> i32\n"
        "    fn missing_one()\n"
        "}\n"
        "extern service CapsLinux {\n"
        "    fn uring_setup()\n"
        "}\n"
    )
    (tmp_path / "x.blood").write_text(bindings)
    base = ("check", "x.h", "x.blood", "--struct", "Color=enum color", "--fail-on-unchecked")

    # Without --allow-unchecked, unchecked entries fail.
    code, out, r = cli(*base, cwd=tmp_path)
    assert code == 1 and not out["ok"] and len(out["unchecked"]) == 5 and r.stderr == "", out
    assert all("allowed" not in e for e in out["unchecked"]), out

    # Repeatable globs matching function, struct, enum, and constant allow them and exit 0.
    allow_all = (
        "--allow-unchecked",
        "std.sys.ProcSys.*",
        "--allow-unchecked",
        "CapsLinux.uring_setup",
        "--allow-unchecked",
        "Myst*",
        "--allow-unchecked",
        "Color",
        "--allow-unchecked",
        "HER?",
    )
    code, out, r = cli(*base, *allow_all, cwd=tmp_path)
    assert code == 0 and out["ok"] and len(out["unchecked"]) == 5 and r.stderr == "", (out, r.stderr)
    assert all(e.get("allowed") is True for e in out["unchecked"]), out

    # A new unchecked entry not covered by the patterns still exits 1.
    code, out, _ = cli(*base, *allow_all[:-2], cwd=tmp_path)
    assert code == 1 and not out["ok"], out
    assert [e.get("constant") for e in out["unchecked"] if not e.get("allowed")] == ["HERE"], out

    # A pattern that matches nothing warns on stderr (deduplicated).
    code, out, r = cli(*base, *allow_all, "--allow-unchecked", "stale.*", "--allow-unchecked", "stale.*", cwd=tmp_path)
    assert code == 0 and out["ok"], out
    assert r.stderr == "blood-bindgen: --allow-unchecked 'stale.*' matches nothing\n"

    # --allow-unchecked never hides an incorrect declaration even if its name matches.
    (tmp_path / "x.blood").write_text(bindings.replace("fn ok(a: i32) -> i32", "fn bad(a: i64) -> i32"))
    code, out, _ = cli(*base, *allow_all, cwd=tmp_path)
    assert code == 1 and not out["ok"] and out["incorrect"], out


def test_check_only_and_exclude_globs(tmp_path):
    (tmp_path / "x.h").write_text("int foo_ok(int a);\nint foo_bad(int a);\nint legacy_bad(int a);\n")
    bindings = (
        "extern service L {\n"
        "    fn foo_ok(a: i32) -> i32\n"
        "    fn foo_bad(a: i64) -> i32\n"
        "    fn legacy_bad(a: i64) -> i32\n"
        "    fn missing_one()\n"
        "}\n"
    )
    (tmp_path / "x.blood").write_text(bindings)
    base = ("check", "x.h", "x.blood")

    # Without filtering, both incorrect declarations fail the check.
    code, out, r = cli(*base, cwd=tmp_path)
    assert code == 1 and not out["ok"] and r.stderr == "", out
    assert {e["function"] for e in out["incorrect"]} == {"L.foo_bad", "L.legacy_bad"}, out

    # --only keeps matching declarations in every list and drops the rest.
    code, out, r = cli(*base, "--only", "L.foo*", cwd=tmp_path)
    assert code == 1 and not out["ok"] and r.stderr == "", out
    assert [e["function"] for e in out["correct"]] == ["L.foo_ok"], out
    assert [e["function"] for e in out["incorrect"]] == ["L.foo_bad"], out
    assert out["unchecked"] == [], out

    # Filtering out every incorrect declaration turns the exit code 0.
    code, out, _ = cli(*base, "--only", "L.foo_ok", cwd=tmp_path)
    assert code == 0 and out["ok"] and out["incorrect"] == [], out

    # --exclude overrides --only, and filtering happens before --fail-on-unchecked.
    code, out, r = cli(
        *base,
        "--only",
        "L.*",
        "--exclude",
        "L.legacy_*",
        "--exclude",
        "L.foo_bad",
        "--fail-on-unchecked",
        "--allow-unchecked",
        "L.missing_one",
        cwd=tmp_path,
    )
    assert code == 0 and out["ok"] and r.stderr == "", (out, r.stderr)
    assert [e["function"] for e in out["correct"]] == ["L.foo_ok"], out
    assert out["incorrect"] == [], out
    assert [e["function"] for e in out["unchecked"]] == ["L.missing_one"], out

    # An --exclude pattern that matches nothing only warns, deduplicated.
    code, out, r = cli(*base, "--exclude", "also-stale.*", "--exclude", "also-stale.*", cwd=tmp_path)
    assert code == 1 and not out["ok"], out
    assert r.stderr == "blood-bindgen: --exclude 'also-stale.*' matches nothing\n"

    # An --only pattern that matches nothing is a usage error, even next to one that matches.
    code, out, _ = cli(*base, "--only", "L.g*", cwd=tmp_path)
    assert (code, out["ok"], out["error"]) == (2, False, "usage error"), out
    assert out["details"] == ["--only 'L.g*' matches nothing"], out

    code, out, _ = cli(*base, "--only", "L.*", "--only", "stale.*", "--only", "stale.*", cwd=tmp_path)
    assert (code, out["details"]) == (2, ["--only 'stale.*' matches nothing"]), out

    # An --only pattern that matches keeps the exit code of the check.
    code, out, _ = cli(*base, "--only", "L.*", cwd=tmp_path)
    assert code == 1 and out["incorrect"], out


def test_format_check_text_marks_allowed_unchecked():
    from blood_bindgen.cli import format_check_text

    report = {
        "ok": True,
        "correct": [{"function": "ok"}],
        "incorrect": [],
        "unchecked": [
            {"file": "b.blood", "line": 3, "function": "allowed_fn", "why": "missing", "allowed": True},
            {"file": "b.blood", "line": 7, "function": "blocked_fn", "why": "other"},
        ],
    }
    lines = format_check_text(report)
    assert lines[0] == "b.blood:3: allowed_fn: unchecked, allowed (missing)"
    assert lines[1] == "b.blood:7: blocked_fn: unchecked (other)"
    assert lines[2] == "1 correct, 0 incorrect, 2 unchecked"


def test_format_check_markdown():
    from blood_bindgen.cli import format_check_markdown

    clean = {"ok": True, "correct": [{"function": "ok"}], "incorrect": [], "unchecked": []}
    assert format_check_markdown(clean) == [
        "### blood-bindgen check",
        "",
        "| Status | Count |",
        "| --- | ---: |",
        "| correct | 1 |",
        "| incorrect | 0 |",
        "| unchecked | 0 |",
    ]

    report = {
        "ok": False,
        "correct": [{"function": "good_fn"}],
        "incorrect": [
            {
                "file": "a|b.blood",
                "line": 12,
                "function": "bad_fn",
                "differences": ["arg 1: i32 | u32", "return\ntype differs"],
            }
        ],
        "unchecked": [
            {"file": "b.blood", "line": 3, "function": "allowed_fn", "why": "a | b\nc", "allowed": True},
            {"file": "b.blood", "line": 7, "constant": "MY_CONST", "why": "macro\r\nnot scalar"},
        ],
    }
    assert format_check_markdown(report) == [
        "### blood-bindgen check",
        "",
        "| Status | Count |",
        "| --- | ---: |",
        "| correct | 1 |",
        "| incorrect | 1 |",
        "| unchecked | 2 |",
        "",
        "| Declaration | Location | Differences |",
        "| --- | --- | --- |",
        r"| `bad_fn` | `a\|b.blood:12` | `arg 1: i32 \| u32; return type differs` |",
        "",
        "| Declaration | Location | Reason |",
        "| --- | --- | --- |",
        r"| `allowed_fn` | `b.blood:3` | `a \| b c` (allowed) |",
        "| `MY_CONST` | `b.blood:7` | `macro not scalar` |",
    ]
    assert format_check_markdown(report, quiet=True, fail_on_unchecked=True) == [
        "### blood-bindgen check",
        "",
        "| Declaration | Location | Differences |",
        "| --- | --- | --- |",
        r"| `bad_fn` | `a\|b.blood:12` | `arg 1: i32 \| u32; return type differs` |",
        "",
        "| Declaration | Location | Reason |",
        "| --- | --- | --- |",
        "| `MY_CONST` | `b.blood:7` | `macro not scalar` |",
    ]


@pytest.mark.parametrize(
    "text, cell",
    [
        ("[a](https://b.example) <img src=x> @c", "`[a](https://b.example) <img src=x> @c`"),
        ("a` @c `b", "`` a` @c `b ``"),
        ("```", "```` ``` ````"),
        ("a\r\nb\rc\nd", "`a b c d`"),
    ],
)
def test_markdown_shows_text_of_the_bindings_as_code(text, cell):
    from blood_bindgen.cli import format_check_markdown

    entry = {"file": text, "line": 1, "constant": "S", "differences": [text], "why": text}
    lines = format_check_markdown({"correct": [], "incorrect": [entry], "unchecked": [entry]})
    rows = [line for line in lines if line.startswith("| `S` |")]
    assert len(rows) == 2 and all(row.endswith(f" | {cell} |") for row in rows), rows


def test_check_format_markdown_cli(tmp_path):
    (tmp_path / "lib.h").write_text("int ok(int x);\nint bad(int x);\n")
    (tmp_path / "b.blood").write_text(
        "extern service L {\n"
        "    fn ok(x: i32) -> i32\n"
        "    fn bad(x: i64) -> i32\n"
        "    fn missing_one()\n"
        "    fn missing_two()\n"
        "}\n"
    )
    r = subprocess.run(
        [
            sys.executable,
            "-m",
            "blood_bindgen",
            "check",
            "lib.h",
            "b.blood",
            "--format",
            "markdown",
            "--allow-unchecked",
            "L.missing_one",
            "--allow-unchecked",
            "L.stale_*",
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert r.stderr == "blood-bindgen: --allow-unchecked 'L.stale_*' matches nothing\n"
    assert "### blood-bindgen check" in r.stdout
    assert "| correct | 1 |" in r.stdout
    assert "| incorrect | 1 |" in r.stdout
    assert "| unchecked | 2 |" in r.stdout
    assert "| `L.bad` |" in r.stdout
    assert "| `L.missing_one` |" in r.stdout and "(allowed) |" in r.stdout
    assert "| `L.missing_two` |" in r.stdout

    # Passing check exits 0 and omits problem tables when only correct entries exist.
    r_ok = subprocess.run(
        [
            sys.executable,
            "-m",
            "blood_bindgen",
            "check",
            "lib.h",
            "b.blood",
            "--only",
            "L.ok",
            "--format",
            "markdown",
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert r_ok.returncode == 0, (r_ok.stdout, r_ok.stderr)
    assert "| correct | 1 |" in r_ok.stdout
    assert "| Declaration | Location | Differences |" not in r_ok.stdout
    assert "| Declaration | Location | Reason |" not in r_ok.stdout


def test_format_check_text_quiet():
    from blood_bindgen.cli import format_check_text

    report = {
        "ok": False,
        "correct": [{"function": "ok"}],
        "incorrect": [{"file": "b.blood", "line": 2, "function": "bad_fn", "differences": ["return differs"]}],
        "unchecked": [
            {"file": "b.blood", "line": 3, "function": "allowed_fn", "why": "missing", "allowed": True},
            {"file": "b.blood", "line": 7, "function": "blocked_fn", "why": "other"},
        ],
    }
    assert format_check_text(report, quiet=True) == ["b.blood:2: bad_fn: return differs"]
    assert format_check_text(report, quiet=True, fail_on_unchecked=True) == [
        "b.blood:2: bad_fn: return differs",
        "b.blood:7: blocked_fn: unchecked (other)",
    ]
    clean = {"ok": True, "correct": [{"function": "ok"}], "incorrect": [], "unchecked": []}
    assert format_check_text(clean, quiet=True) == []


@pytest.mark.parametrize("fmt", ["text", "markdown"])
def test_check_quiet_cli(tmp_path, fmt):
    (tmp_path / "lib.h").write_text("int ok(int x);\nint bad(int x);\n")
    (tmp_path / "b.blood").write_text(
        "extern service L {\n"
        "    fn ok(x: i32) -> i32\n"
        "    fn bad(x: i64) -> i32\n"
        "    fn missing_one()\n"
        "    fn missing_two()\n"
        "}\n"
    )
    run = lambda *extra: subprocess.run(  # noqa: E731
        [sys.executable, "-m", "blood_bindgen", "check", "lib.h", "b.blood", "--format", fmt, *extra],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )

    # Only correct entries under --quiet: empty stdout and exit 0.
    r = run("--only", "L.ok", "--quiet")
    assert r.returncode == 0 and r.stdout == "" and r.stderr == "", (r.stdout, r.stderr)

    # Unchecked entries without --fail-on-unchecked: omitted under --quiet, exit 0.
    r = run("--exclude", "L.bad", "-q")
    assert r.returncode == 0 and r.stdout == "" and r.stderr == "", (r.stdout, r.stderr)

    # Unchecked entries with --fail-on-unchecked: only non-allowed unchecked lines are printed.
    r = run(
        "--exclude",
        "L.bad",
        "--fail-on-unchecked",
        "--allow-unchecked",
        "L.missing_one",
        "--quiet",
    )
    assert r.returncode == 1 and r.stderr == "", (r.stdout, r.stderr)
    if fmt == "markdown":
        assert "| Declaration | Location | Reason |" in r.stdout
        assert "| `L.missing_two` |" in r.stdout and "L.missing_one" not in r.stdout
        assert "| Status |" not in r.stdout
    else:
        lines = r.stdout.splitlines()
        assert len(lines) == 1 and "L.missing_two" in lines[0] and "unchecked" in lines[0], lines

    # When all unchecked entries are allowed under --fail-on-unchecked --quiet: empty stdout, exit 0.
    r = run(
        "--exclude",
        "L.bad",
        "--fail-on-unchecked",
        "--allow-unchecked",
        "L.missing_*",
        "--quiet",
    )
    assert r.returncode == 0 and r.stdout == "" and r.stderr == "", (r.stdout, r.stderr)

    # Incorrect entries: printed without unchecked lines or summary line.
    r = run("--quiet")
    assert r.returncode == 1 and r.stderr == "", (r.stdout, r.stderr)
    if fmt == "markdown":
        assert "| Declaration | Location | Differences |" in r.stdout
        assert "| `L.bad` |" in r.stdout and "Reason" not in r.stdout and "| Status |" not in r.stdout
    else:
        lines = r.stdout.splitlines()
        assert len(lines) == 1 and "L.bad" in lines[0], lines

    # JSON output remains intact with --quiet.
    code, out, r_json = cli("check", "lib.h", "b.blood", "--only", "L.ok", "--format", "json", "-q", cwd=tmp_path)
    assert code == 0 and out["ok"] and len(out["correct"]) == 1 and r_json.stderr == "", out


def test_check_format_sarif(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.h").write_text("void good(int x); void bad(int x);\n")
    (tmp_path / "my b.blood").write_text(
        "extern service L {\n    fn good(x: i32)\n    fn bad(x: f32)\n    fn odd(x: i32)\n}\n"
    )

    def sarif(*flags):
        with pytest.raises(SystemExit) as stopped:
            main(["check", "x.h", "my b.blood", "--format", "sarif", *flags])
        log = json.loads(capsys.readouterr().out)
        assert log["version"] == "2.1.0" and "sarif-2.1.0" in log["$schema"]
        (run,) = log["runs"]
        assert {r["ruleId"] for r in run["results"]} <= {r["id"] for r in run["tool"]["driver"]["rules"]}
        return stopped.value.code, run["results"]

    code, (result,) = sarif()
    assert (code, result["ruleId"]) == (1, "incorrect")
    assert result["message"]["text"].startswith("L.bad: ")
    place = result["locations"][0]["physicalLocation"]
    assert place == {"artifactLocation": {"uri": "my%20b.blood"}, "region": {"startLine": 3}}
    assert sarif("-q") == (1, [result])
    assert sarif("--only", "L.good") == (0, [])
    code, (result,) = sarif("--only", "L.odd", "--fail-on-unchecked")
    assert (code, result["ruleId"]) == (1, "unchecked")
    assert sarif("--only", "L.odd", "--fail-on-unchecked", "--allow-unchecked", "L.odd") == (0, [])


@pytest.mark.parametrize(
    ("type_name", "expected_hint", "forbidden"),
    [
        ("uid_t", "sys/types.h", "stdio.h"),
        ("size_t", "stddef.h", "stdio.h"),
        ("fsblkcnt_t", "--include HEADER", "stdio.h"),
    ],
)
def test_unknown_type_hint_does_not_mislead_with_stdio(tmp_path, capsys, type_name, expected_hint, forbidden):
    header = tmp_path / "x.h"
    header.write_text(f"#include <stdbool.h>\nint f({type_name} n);\n")
    with pytest.raises(SystemExit) as stopped:
        main(["generate", str(header), "--name", "L", "-o", str(tmp_path / "out")])
    assert stopped.value.code != 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert expected_hint in payload["fix"]
    assert forbidden not in payload["fix"]
