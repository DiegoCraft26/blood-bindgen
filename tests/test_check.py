"""`check` compares Blood declarations that somebody wrote by hand with the C header."""

import json
import pathlib
import subprocess
import sys

import pytest
from test_cli import cli, generated, needs_blood

from blood_bindgen import source, target
from blood_bindgen.check import check as compare

HEADERS = pathlib.Path(__file__).parent / "headers"
HEADER = HEADERS / "hand_written.h"

BINDINGS = """namespace hand

@repr(C) @derive(Copy)
pub struct Vector { x: f32, y: f32 }

@repr(C) @derive(Copy)
pub struct Rect { at: Vector, width: i32, height: i32, name: [u8; 8] }

@repr(transparent) @derive(Copy)
pub struct Window { priv raw: u64 }

pub extern service Hand {
    fn area(r: Rect) -> i32 = "area"
    fn grow(mut r: Rect, by: i32) = "grow"
    fn add(move a: Vector, move b: Vector) -> Vector = "add"
    fn sum(items: [f32]) -> f32 = "sum"
    fn open(title: std.ffi.CStr, mode: i32) -> Option<Window> = "window_open"
    fn close(w: Window) = "window_close"
    fn each(count: i32, done: std.ffi.CFn<fn(move Vector)>) = "each"
    fn ticks() -> std.ffi.CLong = "ticks"
}
"""


def check(tmp_path, bindings, header=HEADER, *args):
    (tmp_path / "hand.blood").write_text(bindings)
    code, out, _ = cli("check", header, tmp_path / "hand.blood", *args)
    return code, out


def names(entries):
    return [e.get("function") or e["struct"] for e in entries]


def test_correct_bindings(tmp_path):
    code, out = check(tmp_path, BINDINGS)
    assert (code, out["ok"], out["incorrect"], out["unchecked"]) == (0, True, [], []), out
    assert len(out["correct"]) == 10
    pairs = {e["struct"]: (e["c"], e["matched_by"]) for e in out["correct"] if "struct" in e}
    notes = {names([e])[0]: e["not_stated"] for e in out["correct"] if "not_stated" in e}
    assert notes == {f"Hand.{f}": ["Window does not say what struct window * points to"] for f in ("open", "close")}
    assert pairs == {"Vector": ("vec", "use in signatures"), "Rect": ("struct rect", "use in signatures")}


@pytest.mark.parametrize(
    "good, bad, broken",
    [
        ("by: i32", "by: i64", "Hand.grow"),
        ("by: i32", "by: u32", "Hand.grow"),
        ("by: i32", "by: f32", "Hand.grow"),
        ("by: i32)", "by: i32, extra: i32)", "Hand.grow"),
        ("fn area(r: Rect) -> i32", "fn area(r: Rect) -> bool", "Hand.area"),
        ("fn area(r: Rect)", "fn area(move r: Rect)", "Hand.area"),
        ("move a: Vector", "a: Vector", "Hand.add"),
        ("items: [f32]", "@ptr items: [f32]", "Hand.sum"),
        ("items: [f32]", "items: [f64]", "Hand.sum"),
        ("fn(move Vector)", "fn(i32)", "Hand.each"),
        ("ticks() -> std.ffi.CLong", "ticks() -> i32", "Hand.ticks"),
        ("x: f32, y: f32", "y: f32, x: f32", "Vector"),
        ("x: f32, y: f32", "x: f64, y: f32", "Vector"),
        ("width: i32, height: i32", "height: i32, width: i32", "Rect"),
        ("name: [u8; 8]", "name: [u8; 16]", "Rect"),
        ("name: [u8; 8]", "name: std.ffi.CStr", "Rect"),
    ],
)
def test_wrong_bindings(good, bad, broken, tmp_path):
    assert good in BINDINGS
    code, out = check(tmp_path, BINDINGS.replace(good, bad))
    assert code == 1 and not out["ok"], out
    assert broken in names(out["incorrect"]) and broken not in names(out["correct"]), out


@pytest.mark.parametrize(
    "good, bad, name, why",
    [
        ('= "ticks"', '= "tocks"', "Hand.ticks", "no function with the symbol tocks"),
        ("mut r: Rect", "r: Rect", "Hand.grow", "not const"),
        ("fn area(r: Rect)", "fn area(r: other.Thing)", "Hand.area", "not declared in the files given"),
        ("by: i32", "by: str", "Hand.grow", "cannot cross the C ABI"),
        ("fn grow(mut r: Rect, by: i32)", "fn grow(mut r: Rect, by: (i32) -> i32)", "Hand.grow", "closure"),
        ("@repr(C) @derive(Copy)\npub struct Vector", "pub struct Vector", "Vector", "not @repr(C)"),
    ],
)
def test_what_cannot_be_compared_is_not_correct(good, bad, name, why, tmp_path):
    assert good in BINDINGS
    _, out = check(tmp_path, BINDINGS.replace(good, bad))
    assert name not in names(out["correct"]), out
    reasons = {e.get("function") or e["struct"]: e["why"] for e in out["unchecked"]}
    assert why in reasons[name], out


def test_an_attribute_does_not_reach_the_next_declaration(tmp_path):
    text = BINDINGS.replace("@repr(C) @derive(Copy)\npub struct Vector", "@repr(C)\nenum E { A }\npub struct Vector")
    _, out = check(tmp_path, text)
    assert "Vector" not in names(out["correct"])


def test_struct_pairs_can_be_chosen(tmp_path):
    lone = "@repr(C) pub struct Thing { a: f32, b: f32 }"
    _, out = check(tmp_path, lone)
    assert names(out["unchecked"]) == ["Thing"] and "--struct" in out["unchecked"][0]["why"]
    code, out = check(tmp_path, lone, HEADER, "--struct", "Thing=vec")
    assert code == 0 and out["correct"][0]["matched_by"] == "--struct", out


def test_struct_pair_identifies_the_missing_side(tmp_path):
    for pair, side, suggestion in [("Vectr=vec", "Blood", "Vector"), ("Vector=vecc", "C", "vec")]:
        code, out = check(tmp_path, BINDINGS, HEADER, "--struct", pair)
        assert code == 2
        assert f"unknown {side}" in out["details"][0]
        assert f"did you mean {suggestion}?" in out["details"][0]


def test_fail_on_unchecked_is_opt_in(tmp_path):
    lone = "@repr(C) pub struct Thing { a: f32, b: f32 }"
    code, out = check(tmp_path, lone)
    assert code == 0 and out["ok"] and out["unchecked"]
    code, strict = check(tmp_path, lone, HEADER, "--fail-on-unchecked")
    assert code == 1 and not strict["ok"] and strict["unchecked"] == out["unchecked"]
    code, matched = check(tmp_path, lone, HEADER, "--fail-on-unchecked", "--struct", "Thing=vec")
    assert code == 0 and matched["ok"] and not matched["unchecked"]


def test_usage_errors(tmp_path):
    for bindings, args, error in [
        ("fn f() {}", [], "nothing to check"),
        (BINDINGS, ["--struct", "Nothing=vec"], "unknown name in --struct"),
        (BINDINGS, ["--struct", "Vector"], "invalid --struct"),
        (BINDINGS, ["--struct", "Vector=vec", "--struct", "Vector=struct rect"], "duplicate --struct"),
        (BINDINGS, [tmp_path / "missing.blood"], "bindings not found"),
        ("extern service S {\n    @c_symbol(f) fn f()\n}\n", [], "could not read the Blood file"),
    ]:
        code, out = check(tmp_path, bindings, HEADER, *args)
        assert (code, out["error"]) == (2, error), out
    code, out = check(tmp_path, BINDINGS, HEADER, "--struct", "Vector=vec", "--struct", "Vector=struct rect")
    assert (code, out["error"], out["fix"], out["details"]) == (
        2,
        "duplicate --struct",
        "pair each Blood type with one C type",
        ["Vector"],
    ), out


@pytest.mark.parametrize("header", sorted(HEADERS.glob("*.h")), ids=lambda p: p.stem)
def test_generated_bindings_are_never_incorrect(header, tmp_path):
    code, _, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0
    command = [sys.executable, "-m", "blood_bindgen", "check", header, tmp_path / "src/bindings.blood"]
    out = json.loads(subprocess.run(command, capture_output=True, text=True).stdout)
    if out.get("error") == "nothing to check":
        return
    assert out["incorrect"] == [], out
    if header.stem not in ("parameter_names", "top_level_clashes"):  # names that no reader could pair
        assert out["unchecked"] == [], out


HANDLE = "@repr(transparent) pub struct H { priv raw: u64 }\n"
BARE = "@repr(transparent) pub struct Bare { pub raw: u64 }\n"
CFN = "std.ffi.CFn<fn({})>"
OPAQUE = "@repr(C) pub struct O { priv opaque: u8 }\n"


def one(declaration):
    return f"extern service S {{\n    {declaration}\n}}\n"


def struct(name, fields, layout="C"):
    return f"@repr({layout}) pub struct {name} {{ {fields} }}\n"


def judge(tmp_path, c, blood, *args):
    """{name: (list, reason)} of every entry in the report."""
    (tmp_path / "case.h").write_text("#include <stddef.h>\n#include <stdint.h>\n" + c)
    _, out = check(tmp_path, blood, tmp_path / "case.h", *args)
    assert "error" not in out, out
    return {
        e.get("function") or e["struct"]: (kind, str(e.get("differences") or e.get("why") or ""))
        for kind in ("correct", "incorrect", "unchecked")
        for e in out[kind]
    }


@pytest.mark.parametrize(
    "c, blood, name, kind",
    [
        ("void f(double x);", HANDLE + one("fn f(x: H)"), "S.f", "incorrect"),
        ("void f(float x);", HANDLE + one("fn f(x: H)"), "S.f", "incorrect"),
        ("typedef struct { uint64_t v; } t; void f(t x);", HANDLE + one("fn f(x: H)"), "S.f", "unchecked"),
        ("enum e : uint64_t { A }; void f(enum e x);", HANDLE + one("fn f(x: H)"), "S.f", "correct"),
        (
            "typedef struct { int x, y; } s; void f(s (*cb)(void));",
            one(f"fn f(cb: {CFN.format('')[:-1]} -> i32>)"),
            "S.f",
            "incorrect",
        ),
        ("void f(int *x);", one("fn f(mut x: Option<i32>)"), "S.f", "unchecked"),
        ("void f(int x);", one("fn f(move x: i32)"), "S.f", "unchecked"),
        (
            "struct s { int x; }; void f(struct s v);",
            struct("s", "x: i32") + one("fn f(move v: Option<s>)"),
            "S.f",
            "unchecked",
        ),
        ("const int *f(void);", one("fn f() -> std.ffi.MutPtr<i32>"), "S.f", "unchecked"),
        ("void f(void (*cb)(const int *));", one(f"fn f(cb: {CFN.format('std.ffi.MutPtr<i32>')})"), "S.f", "unchecked"),
        ("void f(int *x);", one("fn f(x: std.ffi.Ptr<i32>)"), "S.f", "unchecked"),
        ("void f(const int *x);", one("fn f(x: std.ffi.MutPtr<i32>)"), "S.f", "correct"),
        ("void f(void (*cb)(void));", one("fn f(cb: i64)"), "S.f", "unchecked"),
        ("struct s { int x; }; void f(struct s *p);", one("fn f(@ptr mut p: [u8])"), "S.f", "unchecked"),
        (
            "void f(const void *p);",
            struct("w", "v: u32") + one("fn f(mut p: w)"),
            "S.f",
            "correct",
        ),  # your own struct where C takes void *
        ("void f(unsigned *p);", struct("w", "v: u32") + one("fn f(mut p: w)"), "S.f", "unchecked"),
        ("void f(long *p);", struct("w", "v: u32") + one("fn f(mut p: w)"), "S.f", "incorrect"),
        ("void f(void (*cb)(void));", one("fn f(cb: std.ffi.Ptr<()>)"), "S.f", "correct"),
        ("void f(void g(void));", one("fn f(g: std.ffi.CFn)"), "S.f", "incorrect"),
        ("void f(void g(void));", one("fn f(g: std.ffi.CFn<i32>)"), "S.f", "incorrect"),
        ("void f(void (*cb)());", one(f"fn f(cb: {CFN.format('')})"), "S.f", "unchecked"),
        ("void f(void cb());", one(f"fn f(cb: {CFN.format('i32')})"), "S.f", "unchecked"),
        ("void f(void *cb);", one(f"fn f(cb: {CFN.format('')})"), "S.f", "unchecked"),
        ("void f(void *s);", one("fn f(s: std.ffi.CStr)"), "S.f", "unchecked"),
        ("void f(const char **p);", one("fn f(p: std.ffi.Ptr<std.ffi.CStr>)"), "S.f", "incorrect"),
        ("void f(const char **p, size_t n);", one("fn f(p: [std.ffi.CStr])"), "S.f", "incorrect"),
        ("void f(const char **p);", one("fn f(mut p: std.ffi.CStr)"), "S.f", "correct"),
        ("enum e { A, MAX = 0xFFFFFFFFu }; void f(enum e x);", one("fn f(x: i32)"), "S.f", "incorrect"),
        ("enum __attribute__((packed)) e { A, B = 200 }; void f(enum e x);", one("fn f(x: i8)"), "S.f", "incorrect"),
        ("enum __attribute__((packed)) e { A, B = 200 }; void f(enum e x);", one("fn f(x: u8)"), "S.f", "correct"),
        ("__attribute__((ms_abi)) void f(int x);", one("fn f(x: i32)"), "S.f", "unchecked"),
        (
            "struct s { int x; }; void f(const struct s a[]);",
            struct("s", "x: i32") + one("fn f(a: s)"),
            "S.f",
            "correct",
        ),
        (
            "struct s { int x; }; void f(struct s a[2]);",
            struct("s", "x: i32") + one("fn f(mut a: s)"),
            "S.f",
            "incorrect",
        ),
        (
            "struct in { int a; int b; }; struct out { struct in in; };",
            struct("inn", "b: i32, a: i32") + struct("out", "in: inn"),
            "out",
            "incorrect",
        ),
        (
            "struct v { float x, y; }; struct r { struct v at; };",
            struct("r", "y: f32, x: f32"),
            "r",
            "incorrect",
        ),
        ("struct s { int foo_bar; int foobar; };", struct("s", "foo_bar: i32, foobar: i32"), "s", "correct"),
        (
            "struct in { int a; char b; }; struct o { struct in i[2]; struct in j; };",
            struct("in", "a: i32, b: i8") + struct("o", "j: in, i: [in; 2]"),
            "o",
            "incorrect",
        ),
        (
            "struct s { union { unsigned in; unsigned input; }; union { unsigned out; unsigned output; }; };",
            struct("a", "in: u32, input: u32", "C, union")
            + struct("b", "out: u32, output: u32", "C, union")
            + struct("s", "x: b, y: a"),
            "s",
            "incorrect",
        ),
        (
            "struct a; struct b; void f(struct a *x, struct b *y);",
            struct("a", "priv opaque: u8")
            + struct("b", "priv opaque: u8")
            + one("fn f(x: std.ffi.MutPtr<b>, y: std.ffi.MutPtr<a>)"),
            "S.f",
            "unchecked",
        ),
        ("struct s { int foo_bar; int foobar; };", struct("s", "foobar: i32, foo_bar: i32"), "s", "incorrect"),
        ("struct BufferSize { int w, h; };", struct("Size", "a: i32, b: i32"), "Size", "unchecked"),
        ("struct lib_color { int r, g; };", struct("color", "r: i32, g: i32"), "color", "correct"),
        ("struct FooBar { int a; }; struct foo_bar { float b; };", struct("foobar", "b: f32"), "foobar", "unchecked"),
        ("struct s { int x; };", "@repr(C)\n@inline\npub struct s { x: f32 }", "s", "incorrect"),
        ("struct s { int x; };", struct("s", "x: f32", "C, nopad"), "s", "incorrect"),
        ("struct s { int x; };", "@repr(C)\n@align(16)\npub struct s { x: i32 }", "s", "unchecked"),
        ("void f(int x);", one("fn f(x: other.i32)"), "S.f", "unchecked"),
        ("void f(int *x);", one("fn f(mut x: other.Option<i32>)"), "S.f", "unchecked"),
        ("void f(void);", "const c: char = '\"'\n" + one('fn f() = "f"') + 'const d: str = "x"', "S.f", "correct"),
        ("void f(int x);", '@target(os: "windows")\n' + one("fn f(x: f32)") + one("fn f(x: i32)"), "S.f", "correct"),
        ("struct s { int *p; };", struct("s", "p: u64"), "s", "correct"),
        ("void f(int fds[2]);", one("fn f(mut fds: i32)"), "S.f", "incorrect"),
        ("struct s { int pw_uid, pw_gid; };", struct("s", "gid: i32, uid: i32"), "s", "incorrect"),
        (
            "struct v { float x, y; }; struct c { struct v offset, target; };",
            struct("v", "y: f32, x: f32") + struct("c", "off: v, tgt: v"),
            "c",
            "incorrect",
        ),
        ("struct s { char len; char name[3]; };", struct("s", "len: [i8; 3], name: i8"), "s", "incorrect"),
        (
            "struct s { int a, __pad0, b, __pad1; };",
            struct("s", "a: i32, pad1: i32, b: i32, pad2: i32"),
            "s",
            "correct",
        ),
        ("void f(int w, int h);", one("fn f(h: i32, w: i32)"), "S.f", "unchecked"),
        ("void f(int *dest, const int *src);", one("fn f(src: u64, dest: u64)"), "S.f", "unchecked"),
        ("void f(int w, int h); void f(int, int);", one("fn f(h: i32, w: i32)"), "S.f", "unchecked"),
        (
            "typedef struct { int x; } P; typedef struct { float x; } FP; void f(const P *p);",
            struct("FP", "x: i32") + one("fn f(p: FP)"),
            "FP",
            "incorrect",
        ),
        ("union u { long a; char c[16]; };", struct("u", "data: [u64; 2]"), "u", "unchecked"),
        (
            "struct __attribute__((packed)) e { int a; int b; };",
            struct("e", "a: i32, b: i32"),
            "e",
            "unchecked",
        ),
        (
            "struct sa { short family; char data[14]; }; struct sa_in { short family; short port[7]; };"
            "void f(const struct sa *a);",
            struct("SaIn", "family: i16, port: [i16; 7]") + one("fn f(a: SaIn)"),
            "S.f",
            "unchecked",
        ),
        (
            "struct a; struct b; void f(struct a *p); void g(struct b *p);",
            HANDLE + one("fn f(p: H)\n fn g(p: H)"),
            "S.f",
            "unchecked",
        ),
        (
            "struct c { char r, g; }; struct o { struct c fg, bg; };",
            struct("c", "red: i8, green: i8") + struct("o", "bg: c, fg: c"),
            "o",
            "incorrect",
        ),
        (
            "struct v { int x, y; }; struct o { struct v lo, hi; };",
            struct("o", "hi: [i32; 2], lo: [i32; 2]"),
            "o",
            "incorrect",
        ),
        ("struct s { float m[3]; };", struct("s", "m1: f32, m2: f32, m3: f32"), "s", "correct"),
        ("__attribute__((swiftcall)) void f(float x);", one("fn f(x: f32)"), "S.f", "unchecked"),
        (
            "struct s { void (__attribute__((ms_abi)) *cb)(int); };",
            struct("s", f"cb: {CFN.format('i32')}"),
            "s",
            "unchecked",
        ),
        ("int *f(void);", one('@c_symbol("f") fn f() -> std.ffi.MutPtr<i32>'), "S.f", "unchecked"),
        ("void f(float x); void g(int x);", one('fn f(x: f32) = r"g"'), "S.f", "incorrect"),
        ("struct s { long x; };", struct("COff", "a: i32") + struct("s", "x: COff"), "s", "incorrect"),
        ("struct a; struct b; void f(struct a *p);", HANDLE.replace("H", "b") + one("fn f(p: b)"), "S.f", "unchecked"),
        ("struct s { int x; };", struct("lib.s", "x: f32"), "s", "incorrect"),
        ("void f(void *p);", HANDLE + one("fn f(mut p: H)"), "S.f", "unchecked"),
        ("#include <sys/uio.h>\nvoid f(const struct iovec *v);", one("fn f(@ptr v: [[u8]])"), "S.f", "unchecked"),
        (
            "typedef union { int *a; float *b; } u __attribute__((transparent_union)); void f(u x);",
            one("fn f(x: std.ffi.MutPtr<i32>)"),
            "S.f",
            "unchecked",
        ),
        ("void f(int x);", "@indirect " + one("fn f(x: f32)"), "S.f", "unchecked"),
        (
            "void f(int x);",
            '@target(os: "windows") priv shareable ' + one("fn f(x: f32)") + one("fn f(x: i32)"),
            "S.f",
            "correct",
        ),
        ("enum e; void f(enum e x);", one("fn f(x: i32)"), "S.f", "unchecked"),
        ("void f(_Float16 x);", one("fn f(x: f32)"), "S.f", "unchecked"),
        ("void f(void);", 'const A: str = "\nextern service X { fn f(x: f32) }\n"\n' + one("fn f()"), "S.f", "correct"),
        ("void f(void);", one("fn f()").replace("S {", "std.r#test.S {"), "std.r#test.S.f", "correct"),
        ("struct s { int x; };", "const N: usize = 1\n" + struct("s", "x: [i32; N]"), "s", "unchecked"),
        ("union u { int i; float f; };", struct("u", "i: i32, f: f32", "C, union"), "u", "correct"),
        ("union u { int i; float f; };", struct("u", "i: i32, f: i32", "C, union"), "u", "incorrect"),
        ("union u { int i; float f; };", struct("u", "f: f32, i: i32", "C, union"), "u", "unchecked"),
        ("union u { int i; float f; };", struct("u", "i: i32", "C, union"), "u", "unchecked"),
        ("union u { int i; float f; };", struct("u", "i: i32, f: f32"), "u", "incorrect"),
        ("struct u { int i; };", struct("u", "i: i32", "C, union"), "u", "incorrect"),
        (
            "struct s { int k; union { int i; float f; } v; };",
            struct("v", "i: i32, f: i32", "C, union") + struct("s", "k: i32, v: v"),
            "s",
            "incorrect",
        ),
        (
            "struct t { char c[12]; }; union u { double d; struct t t; }; void f(union u x);",
            struct("t", "c: [u8; 12]") + struct("u", "d: f64, t: t", "C, union") + one("fn f(move x: u)"),
            "S.f",
            "correct",
        ),
        ("struct s { unsigned a : 3; };", struct("s", "a: u32"), "s", "unchecked"),
        (  # a name that C has in full wins over the same name without its prefix
            "struct t { int st_mode, st_uid; }; struct s { int mode, uid; struct t stat; };",
            struct("t", "st_mode: i32, st_uid: i32") + struct("s", "mode: i32, uid: i32, stat: t"),
            "s",
            "correct",
        ),
        (  # two arrays that trade lengths
            "struct s { char nonce[12]; char pad[8]; };",
            struct("s", "nonce: [i8; 8], pad: [i8; 12]"),
            "s",
            "incorrect",
        ),
        (  # a shorter array, further on
            "struct s { int x[3]; int y[3]; };",
            struct("s", "x: [i32; 3], q: i32, y: [i32; 2]"),
            "s",
            "incorrect",
        ),
        (  # members of a flattened struct in another order
            "struct in { int g, y, len; }; struct s { struct in y; };",
            struct("s", "y_g: i32, y_y: i32, y: i32"),
            "s",
            "incorrect",
        ),
        (  # crossed members that are written flat
            "struct v { int x; }; struct s { struct v hi, lo; };",
            struct("s", "lo_x: i32, hi_x: i32"),
            "s",
            "incorrect",
        ),
        (  # defaults, with and without commas
            "struct v { float x, y; }; struct s { struct v at; unsigned char a, b; int n; };",
            struct("v", "x: f32 = 0.0\n y: f32 = -1.5")
            + struct("s", "at: v = v { x: 1.0, y: f(2, 3) }, a: u8 = 255\n pub b: u8 = 1 + 2\n n: i32 = 7"),
            "s",
            "correct",
        ),
        ("struct s { int a; float b; };", struct("s", "a: i32 = 1\n b: i32 = 2"), "s", "incorrect"),
        (  # these names look like padding, but they are values
            "struct s { int padding_left, padding_right; };",
            struct("s", "padding_right: i32, padding_left: i32"),
            "s",
            "incorrect",
        ),
        ("struct s { int pad1, x, pad2; };", struct("s", "pad2: i32, x: i32, pad1: i32"), "s", "correct"),
        ("struct s { char v[16]; };", struct("s", "v: [u8; 1_6]"), "s", "correct"),
        ("void f(int x);", "namespace other\n" + one("fn f(x: other.i32)"), "S.f", "unchecked"),
        ("void f(int x);", '@target(arch: "x86_64")\n' + one("fn f(x: f32)"), "S.f", "incorrect"),
        ("void f(void);", 'const A: str = "\\" extern service X {"\n' + one("fn f()"), "S.f", "correct"),
        ("struct s { int *p; };", struct("s", "p: Option<std.ffi.MutPtr<i32>>"), "s", "incorrect"),  # 16 bytes in Blood
        ("struct s { int n; int v[]; };", struct("s", "n: i32"), "s", "unchecked"),
        ("struct s { int k; union { int i; float f; } v; };", struct("s", "k: i32, v: i32"), "s", "unchecked"),
        ("struct s { signed char v[4]; };", struct("s", "v: [u8; 4]"), "s", "incorrect"),
        ("struct s { int x; };", struct("s<T>", "x: i32"), "s", "unchecked"),
        ("struct s { int x; };", "@repr(C) pub(crate) struct s { x: i32 }", "s", "correct"),
        ("struct s { int x; };", struct("s", "x: f32") + struct("s", "x: i32"), "s", "unchecked"),
        ("struct __attribute__((packed)) e { int a, b; };", struct("e", "b: i32, a: i32"), "e", "incorrect"),
        ("union u { int a : 3; int b; };", struct("u", "a: i32, b: i32", "C, union"), "u", "unchecked"),
        ("union u { double d; char c[8]; };", struct("u", "d: f64, c: [u8; 4]", "C, union"), "u", "incorrect"),
    ],
)
def test_verdict(c, blood, name, kind, tmp_path):
    report = judge(tmp_path, c, blood)
    assert report[name][0] == kind, report


FUNCTIONS = [
    ("void f(double (*x)[2]);", "fn f(x: Option<MutPtr<[f64; 2]>>)", "correct"),
    ("void f(double (*x)[2]);", "fn f(x: MutPtr<[f64; 3]>)", "incorrect"),
    ("void f(double (*x)[2]);", "fn f(x: MutPtr<[f32; 2]>)", "incorrect"),
    ("void f(int (*x)[3][4]);", "fn f(x: MutPtr<[[i32; 4]; 3]>)", "correct"),
    ("void f(int (*x)[3][4]);", "fn f(x: MutPtr<[[i32; 3]; 4]>)", "incorrect"),
    ("const double (*f(void))[2];", "fn f() -> Option<Ptr<[f64; 2]>>", "correct"),
    ("const double (*f(void))[2];", "fn f() -> Option<MutPtr<[f64; 2]>>", "unchecked"),  # it could write
    ("void f(double (*x)[2]);", "fn f(x: Ptr<[f64; 2]>)", "unchecked"),  # C could write
    ("void f(double (*x)[2]);", "fn f(x: MutPtr<f64>)", "unchecked"),
    ("struct one { unsigned n; }; struct one f(struct one x);", "fn f(x: u32) -> u32", "correct"),
    ("struct one1 { float n; }; void f(struct one1 x);", "fn f(x: i32)", "incorrect"),
    ("struct one2 { unsigned n; }; void f(struct one2 x);", "fn f(x: u64)", "incorrect"),
    ("long double f(void);", "fn f()", "incorrect"),
    ("typedef void (*any)(void); void f(any cb);", "fn f(cb: std.ffi.CFn<fn(i32) -> i32>)", "unchecked"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i32, ...mode: u32) -> i32", "correct"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i32, ... a: i64, b: f64) -> i32", "correct"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i32) -> i32", "correct"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, ...n: i32) -> i32", "incorrect"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i64, ...mode: u32) -> i32", "incorrect"),
    ("int f(const char *p, int n);", "fn f(p: std.ffi.CStr, ...n: i32) -> i32", "incorrect"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: f32)", "incorrect"),  # C promotes it
    ("void f(int n, ...);", "fn f(n: i32, ...x: i64, y: u8)", "incorrect"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: bool)", "incorrect"),
    ("void f(int n, ...);", "fn f(n: i32, ...mut x: f32, mut y: bool, z: s)", "correct"),  # pointers
    ("void f(int n, ...);", "fn f(n: i32, ...@ptr x: [u8], @ptr mut y: [f32])", "correct"),
    ("void f(int n, ...);", "fn f(n: i32, ...mut x: H)", "correct"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: H, y: Option<H>, move z: H)", "correct"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: Bare)", "unchecked"),  # Blood refuses it
    ("void f(int n, ...);", "fn f(n: i32, ...x: Option<Bare>)", "unchecked"),
    # In an Option, Blood passes the address of a handle, unless its field is `priv`.
    ("void f(struct opaque *p);", "fn f(p: Bare)", "correct"),
    ("void f(struct opaque *p);", "fn f(p: Option<H>)", "correct"),
    ("void f(struct opaque *p);", "fn f(p: Option<Bare>)", "incorrect"),
    ("void f(void *p);", "fn f(p: Option<Bare>)", "unchecked"),
    ("void f(struct opaque **p);", "fn f(mut p: Option<Bare>)", "correct"),
    ("struct opaque *f(void);", "fn f() -> Option<Bare>", "incorrect"),
    ("void f(void (*cb)(struct opaque *));", "fn f(cb: std.ffi.CFn<fn(Option<Bare>)>)", "incorrect"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: [u8])", "unchecked"),  # Blood refuses these when they are called
    ("void f(int n, ...);", "fn f(n: i32, ...move x: s)", "unchecked"),
    ("void f(int n, ...);", "fn f(n: i32, ...mut x: Option<i32>)", "unchecked"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: Missing)", "unchecked"),
    ("void f(int n, ...);", "fn f(n: i32, ...@ptr x: [std.ffi.CStr])", "unchecked"),
    ("void f(int x);", '@objc("openURL:") fn f(o: u64, url: u64) -> bool', "unchecked"),  # not the C function `f`
    ("int f(void);", "fn f()", "correct"),  # it ignores the result
    ("struct big { long v[4]; }; struct big f(void);", "fn f()", "incorrect"),  # C writes this one through a pointer
    (  # the length is missing, and the closure does not hide it
        "void f(const float *v, size_t n, int rate, void (*cb)(int, void *), void *ctx);",
        "fn f(@ptr v: [f32], rate: i32, cb: (i32, std.ffi.Ctx) -> (), ctx: std.ffi.Ctx)",
        "incorrect",
    ),
    (
        "void f(const float *v, size_t n, int rate, void (*cb)(int, void *), void *ctx);",
        "fn f(v: [f32], rate: i32, cb: (i32, std.ffi.Ctx) -> (), ctx: std.ffi.Ctx)",
        "unchecked",
    ),
    ("void f(int x);", "fn f(x: std.ffi.CStr)", "incorrect"),
    ("void f(int x);", "fn f(x: std.ffi.Ptr<i32>)", "incorrect"),
    ("void f(int x);", "fn f(x: std.ffi.CFn<fn()>)", "incorrect"),
    ("void f(int x);", "fn f(x: ())", "unchecked"),
    ("void f(int x);", "fn f(@ptr x: i32)", "unchecked"),
    ("void f(int x);", "fn f(@ptr x: [i32])", "incorrect"),
    ("void f(int x);", "fn f(mut x: i32)", "incorrect"),
    ("void f(int x);", "@indirect fn f(x: i32)", "unchecked"),
    ("void f(int x);", "fn f(x: wrapper)", "unchecked"),
    ("void f(enum e x);", "fn f(x: f32)", "incorrect"),
    ("void f(struct s *p);", "fn f(p: std.ffi.MutPtr<i32>)", "incorrect"),
    ("void f(struct opaque *p);", "fn f(mut p: opaque)", "unchecked"),
    ("void f(const struct s *p);", "fn f(@ptr p: [std.ffi.CStr])", "incorrect"),
    ("void f(void *p);", "fn f(p: mine)", "unchecked"),
    ("void f(const void *p);", "fn f(@ptr p: [f32])", "unchecked"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<std.ffi.CStr>)", "unchecked"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<Missing>)", "unchecked"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<()>)", "correct"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<u8>)", "correct"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<mine>)", "correct"),
    ("void f(void (*p)(void));", "fn f(p: std.ffi.Ptr<i32>)", "unchecked"),
    ("void f(int *cb);", "fn f(cb: std.ffi.CFn<fn()>)", "incorrect"),
    ("void f(void (*cb)(int));", "fn f(cb: std.ffi.CFn<fn(i32, i32)>)", "incorrect"),
    ("struct t { void *p; }; void f(void (*cb)(struct t));", "fn f(cb: std.ffi.CFn<fn(H)>)", "unchecked"),
    ("void f(void (*cb)(int, ...));", "fn f(cb: std.ffi.CFn<fn(i32)>)", "unchecked"),
    ("void f(void (*cb)(int, ...));", "fn f(cb: std.ffi.CFn<fn(i32, i32)>)", "unchecked"),
    ("void f(void (*cb)(int, ...));", "fn f(cb: std.ffi.CFn<fn(i64)>)", "incorrect"),
    ("void f(void (*cb)(int, ...));", "fn f(cb: std.ffi.CFn<fn()>)", "incorrect"),
    ("void f(int v[]);", "fn f(v: std.ffi.MutPtr<i32>)", "unchecked"),
    ("void f(const int *p, size_t n);", "fn f(p: Option<[i32]>)", "unchecked"),
    ("void f(const int *p, int n);", "fn f(p: [i32])", "incorrect"),
    ("void f(void);", "fn f() -> i32", "incorrect"),
    ("void f(void);", "fn f(x: (i32, i32))", "unchecked"),
    ("void f();", "fn f()", "unchecked"),
    ("void f(int x, ...);", "fn f(x: i32)", "correct"),
    ("void f(int x, ...);", "fn f(x: i32, y: i32)", "incorrect" if sys.platform == "darwin" else "unchecked"),
    ("void f(int x, ...);", "fn f(x: i32, mut y: f64)", "incorrect" if sys.platform == "darwin" else "unchecked"),
    ("static inline void f(void) {}", "fn f()", "incorrect"),
    ('__attribute__((visibility("hidden"))) void f(void);', "fn f()", "unchecked"),
    ("int f(void) { return 1; }", "fn f() -> i32", "unchecked"),
]


def test_what_a_function_gets_wrong(tmp_path):
    """All in one header, with a number after each `f`."""
    c = "".join(c.replace("f(", f"f{i}(") + "\n" for i, (c, *_) in enumerate(FUNCTIONS))
    blood = "\n".join(blood.replace("f(", f"f{i}(", 1) for i, (_, blood, _) in enumerate(FUNCTIONS))
    head = "".join(struct(name, "x: i32") for name in ("s", "mine", "opaque")) + struct(
        "wrapper", "x: i32", "transparent"
    )
    report = judge(
        tmp_path, "struct s { int x; }; struct opaque; enum e { A };\n" + c, head + HANDLE + BARE + one(blood)
    )
    for i, (*case, kind) in enumerate(FUNCTIONS):
        assert report[f"S.f{i}"][0] == kind, (case, report[f"S.f{i}"])


@pytest.mark.parametrize("arm, double", [(False, "incorrect"), (True, "unchecked")])
def test_a_float_without_dots(tmp_path, monkeypatch, arm, double):
    """On arm64 Linux, only a `double` is where C looks for it."""
    is_apple, args = target.apple(), target.libclang_args()
    monkeypatch.setattr(target, "libclang_args", lambda: args)
    monkeypatch.setattr(target, "symbol", lambda m: (m[1:] if m.startswith("_") else None) if is_apple else m)
    monkeypatch.setattr(target, "arm", lambda: arm)
    monkeypatch.setattr(target, "apple", lambda: False)
    (tmp_path / "x.h").write_text("void f(int x, ...);")
    (tmp_path / "x.blood").write_text(one('fn d(x: i32, y: f64) = "f"\n fn s(x: i32, y: f32) = "f"'))
    report = compare(str(tmp_path / "x.h"), [str(tmp_path / "x.blood")], [], [], [], [])
    kinds = {e["function"]: kind for kind in ("correct", "incorrect", "unchecked") for e in report[kind]}
    assert kinds == {"S.d": double, "S.s": "incorrect"}


def test_only_dots(tmp_path):
    """C++ has `f(...)`, which Blood declares and does not call."""
    (tmp_path / "x.cpp").write_text('extern "C" void f(...) {}')
    _, out = check(tmp_path, one("fn f(...x: i32)"), tmp_path / "x.cpp")
    assert names(out["unchecked"]) == ["S.f"], out


@pytest.mark.parametrize(
    "pointee, reason",
    [("std.ffi.CStr", "CStr"), ("Missing", "not declared in the files given")],
)
def test_unchecked_void_pointer_reports_a_reason(tmp_path, pointee, reason):
    report = judge(tmp_path, "void f(const void *p);", one(f"fn f(p: std.ffi.Ptr<{pointee}>)"))
    kind, why = report["S.f"]
    assert kind == "unchecked" and reason in why, report


def test_tags_and_typedefs_are_apart(tmp_path):
    c = "typedef struct { int x; } a; struct a { float y; }; struct o { struct in { int x; } i; }; union u { int i; };"
    blood = struct("A", "y: f32") + struct("in", "x: i32") + struct("U", "i: i32", "C, union")
    report = judge(tmp_path, c, blood, "--struct", "A=struct a", "--struct", "U=union u")
    assert {name: kind for name, (kind, _) in report.items()} == {"A": "correct", "in": "correct", "U": "correct"}


def test_a_chosen_struct_is_reported(tmp_path):
    c = "struct Flag { int a; };"
    report = judge(tmp_path, c, OPAQUE, "--struct", "O=Flag")
    assert report["O"][0] == "unchecked", report
    fake = struct("Flag", "is_opaque: u8") + one("fn f(x: std.ffi.Ptr<Flag>)")
    report = judge(tmp_path, c + " void f(const struct Flag *x);", fake)
    assert report["S.f"][0] == "incorrect", report


@pytest.mark.parametrize(
    "blood_expr, expected",
    [
        ("!false", 1),
        ("!true", 0),
        ("!!true", 1),
        ("true && false", 0),
        ("true && true", 1),
        ("false || true", 1),
        ("false || false", 0),
        ("!(true && false)", 1),
        ("(false || true) && !false", 1),
        ("true || false && false", 1),
        ("true == true", 1),
        ("true == false", 0),
        ("true != false", 1),
        ("false != false", 0),
        ("(true != false) && (false == false)", 1),
        ("true == false || !false == true", 1),
        ("(1i32 < 2i32) == !true", 0),
        ("true == 1", None),
        ("0 != false", None),
        ("true != false || true == 1", None),
        ("(false && 1) == false", None),
        ("false < true", None),
        ("true == false == false", None),
    ],
)
def test_boolean_const_expressions(blood_expr, expected):
    from blood_bindgen.source import Tokens, typed

    t = Tokens(blood_expr)
    tokens = []
    while t.peek():
        tokens.append(t.take())
    assert typed(tokens, "bool") == expected


@pytest.mark.parametrize(
    "c",
    [
        "struct a { int x; }; struct b { float x; }; void f(const struct a *p); void g(const struct b *p);",
        "struct a { int x; }; struct b { int y; }; void f(const struct a *p); void g(const struct b *p);",
        "struct a; struct b; void f(const struct a *p); void g(const struct b *p);",
    ],
)
def test_the_order_of_functions_does_not_matter(c, tmp_path):
    opaque = "struct a; " in c
    head = struct("T", "priv opaque: u8" if opaque else "x: i32")
    takes = "std.ffi.Ptr<T>" if opaque else "T"
    functions = [f"fn f(p: {takes})", f"fn g(p: {takes})"]
    first, second = (
        {k: v[0] for k, v in judge(tmp_path, c, head + one("\n".join(order))).items()}
        for order in (functions, functions[::-1])
    )
    assert first == second and first["S.g"] != "correct", (first, second)


BITS = "struct s { unsigned a : 3; int b : 9; unsigned char c; };"


def test_bit_fields_need_the_generated_accessors(tmp_path):
    good, _ = generated(BITS, tmp_path)
    assert judge(tmp_path, BITS, good)["s"][0] == "correct"
    for right, wrong in [("s.bits0_, 0, 3", "s.bits0_, 1, 3"), ("55).to_i64() >> 55", "54).to_i64() >> 54")]:
        assert right in good
        assert judge(tmp_path, BITS, good.replace(right, wrong))["s"][0] == "unchecked"


def test_bit_fields_by_value(tmp_path):
    c = "struct s { int a : 3; };"
    good, _ = generated(c, tmp_path)
    assert judge(tmp_path, c + " void f(struct s x);", good + one("fn f(move x: s)"))["S.f"][0] == "unchecked"


def test_a_shared_placeholder_does_not_depend_on_the_order(tmp_path):
    c = "struct win; struct tex; struct img { struct win *w; }; void f(const struct img *i); void g(struct tex *t);"
    head = struct("Obj", "priv opaque: u8") + struct("Img", "w: std.ffi.MutPtr<Obj>")
    functions = ["fn f(i: Img)", "fn g(t: std.ffi.MutPtr<Obj>)"]
    reports = [judge(tmp_path, c, head + one("\n".join(x))) for x in (functions, functions[::-1])]
    first, second = ({name: kind for name, (kind, _) in r.items()} for r in reports)
    assert first == second and first["S.f"] == "unchecked", reports


def test_one_bad_struct_in_a_web_of_pointers(tmp_path):
    n = 30
    c = "struct z0 { int a; };" + "".join(f"struct z{i} {{ struct z{i - 1} *p, *q; }};" for i in range(1, n))
    blood = struct("z0", "a: f32") + "".join(
        struct(f"z{i}", f"p: std.ffi.MutPtr<z{i - 1}>, q: std.ffi.MutPtr<z{i - 1}>") for i in range(1, n)
    )
    assert judge(tmp_path, c, blood)["z0"][0] == "incorrect"


def test_a_very_long_chain_of_structs(tmp_path):
    n = 400
    c = "struct z0 { int a; };" + "".join(f"struct z{i} {{ struct z{i - 1} *p; }};" for i in range(1, n))
    blood = struct("z0", "a: i32") + "".join(struct(f"z{i}", f"p: std.ffi.MutPtr<z{i - 1}>") for i in range(1, n))
    assert judge(tmp_path, f"{c} void f(struct z{n - 1} *x);", blood + one(f"fn f(mut x: z{n - 1})"))


def test_structs_that_point_to_each_other(tmp_path):
    names = [f"n{i}" for i in range(9)]
    c = "".join(f"struct {n};" for n in names)
    c += "".join(f"struct {n} {{ " + "".join(f"struct {m} *{m}; " for m in names) + "};" for n in names)
    blood = "".join(struct(n, ", ".join(f"{m}: std.ffi.MutPtr<{m}>" for m in names)) for n in names)
    assert {kind for kind, _ in judge(tmp_path, c, blood).values()} == {"correct"}


def test_bit_field_structs_that_swap_places(tmp_path):
    c = BITS + " struct o { struct s p; struct s q; };"
    good, _ = generated(c, tmp_path)
    swapped = good.replace("p: s\n", "P\n").replace("q: s\n", "p: s\n").replace("P\n", "q: s\n")
    assert swapped != good
    assert judge(tmp_path, c, good)["o"][0] == "correct"
    assert judge(tmp_path, c, swapped)["o"][0] == "incorrect"
    broken = good + "\nfn bindgen_get32(words: [u32], at: u64, width: u64) -> u64 { 0 }\n"
    assert judge(tmp_path, c, broken)["s"][0] == "unchecked"


SOURCE = """
#include <string.h>
#include "hand.h"
struct window { int mode; };
static struct window one;
int area(const struct rect *r) { return r->width * r->height; }
void grow(struct rect *r, int by) { r->width += by; }
vec add(vec a, vec b) { return (vec){a.x + b.x, a.y + b.y}; }
float sum(const float *items, size_t count) { float t = 0; while (count--) t += *items++; return t; }
window *window_open(const char *title, enum mode mode) { one.mode = mode; return strlen(title) ? &one : 0; }
void window_close(window *w) { w->mode = 0; }
void each(int count, void (*done)(vec v)) { for (int i = 0; i < count; i++) done((vec){i, 1}); }
long ticks(void) { return 42; }
"""

TESTS = """
@c_fn("hand_check_vector")
fn check_vector(move v: Vector) { assert v.y == 1.0 }

extern service Callbacks {
    @c_symbol("hand_check_vector") fn check_vector() -> std.ffi.CFn<fn(move Vector)>
}

test "the bindings that check accepts work" {
    provide { Hand, Callbacks } {
        let name: [u8; 8] = [0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8]
        let r = Rect { at: Vector { x: 0.0, y: 0.0 }, width: 2, height: 3, name: name }
        assert Hand.area(r) == 6
        Hand.grow(mut r, 2)
        assert r.width == 4
        assert Hand.add(Vector { x: 1.0, y: 2.0 }, Vector { x: 3.0, y: 4.0 }).y == 6.0
        assert Hand.sum([1.5f32, 2.0f32]) == 3.5
        let w = Hand.open(c"main", 1) ?? Window { raw: 0u64 }
        Hand.close(w)
        Hand.each(2, Callbacks.check_vector())
        assert Hand.ticks().to_i64() == 42
    }
}
"""


@needs_blood
def test_accepted_bindings_call_c(tmp_path):
    symbols = [line.split('"')[1] for line in BINDINGS.splitlines() if '= "' in line]
    listed = ", ".join(f'"{s}"' for s in [*symbols, "hand_*"])
    (tmp_path / "src").mkdir()
    (tmp_path / "native").mkdir()
    (tmp_path / "native/hand.h").write_text(HEADER.read_text())
    (tmp_path / "native/hand.c").write_text(SOURCE)
    (tmp_path / "package.blood").write_text(
        f'Package {{\n    name: "hand"\n    src: "src"\n    ffi: Ffi {{\n        symbols: [{listed}]\n'
        '        common: Link { c_sources: ["native/hand.c"] }\n    }\n}\n'
    )
    (tmp_path / "src/hand.blood").write_text(BINDINGS + TESTS)
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_const_arrays_and_your_own_types(tmp_path):
    (tmp_path / "h.h").write_text(
        "struct info { int a; long b; };\nvoid keep(void *p);\nint salt(const unsigned char k[4]);\n"
        "void text(const void *p);\nint on_event(void);\ntypedef struct obj obj;\nvoid list(const char *const *v);\n"
        "void each(int (*cb)(const struct info *p));\nvoid all(int (*cb)(obj **p));\n"
    )
    (tmp_path / "a.blood").write_text(
        """namespace a
@repr(C) struct info { a: i32, b: i32 }
@repr(C) struct mine { n: i32 }
@repr(C, union) struct either { i: i32, f: f32 }
@c_fn("on_event")
fn on_event() -> f64 { 0.0 }
@c_fn("app_row")
fn row(n: i32) -> i32 { n }
// @c_fn("nope")
@repr(transparent) struct handle { bits: u64 }
struct plain { n: i32 }
@repr(C) struct text { s: str }
extern service S {
    fn keep(mut p: info) = "keep"
    fn keep_mine(mut p: mine) = "keep"
    fn salt(@ptr k: [u8]) -> i32 = "salt"
    fn text(p: std.ffi.Ptr<std.ffi.CStr>) = "text"
    fn on_event() -> f64 = "on_event"
    fn list(@ptr v: [std.ffi.CStr]) = "list"
    fn each(cb: std.ffi.CFn<fn(mut info) -> i32>) = "each"
    fn all(cb: std.ffi.CFn<fn(mut handle) -> i32>) = "all"
    @c_symbol("app_row")
    fn getter() -> std.ffi.CFn<fn(i32) -> i32>
    fn called() -> std.ffi.CFn<fn(i32) -> i32> = "app_row"
    fn nope() -> i32 = "nope"
    fn keep_plain(mut p: plain) = "keep"
    fn keep_text(mut p: text) = "keep"
}
"""
    )
    code, out, _ = cli("check", "h.h", "a.blood", cwd=tmp_path)
    assert code == 1, out
    names = {
        kind: {e.get("function", e.get("struct")) for e in out[kind]} for kind in ("correct", "incorrect", "unchecked")
    }
    assert names == {
        "correct": {"S.keep", "S.keep_mine", "S.salt"},
        "incorrect": {"info", "S.on_event", "S.list"},
        "unchecked": {
            "either",
            "text",
            "S.each",
            "S.all",
            "S.called",
            "S.nope",
            "S.keep_plain",
            "S.keep_text",
            "S.text",
        },
    }


def test_a_va_list_is_not_compared(tmp_path):
    (tmp_path / "v.h").write_text("#include <stdarg.h>\nint f(va_list args);\n")
    bindings = (
        "@repr(C) @derive(Copy)\nstruct List { at: u64 }\n"
        'extern service V {\n    fn f(mut args: Option<List>) -> i32 = "f"\n}\n'
    )
    code, out = check(tmp_path, bindings, tmp_path / "v.h")
    assert (code, out["unchecked"][0]["why"]) == (0, "args: va_list"), out


@pytest.mark.parametrize("byte", ["i8", "u8"])
def test_an_array_of_plain_char_takes_either_sign(byte, tmp_path):
    (tmp_path / "c.h").write_text("struct label { char name[4]; };\nint f(const struct label *l);\n")
    bindings = (
        f"@repr(C) @derive(Copy)\nstruct label {{ name: [{byte}; 4] }}\n"
        'extern service C {\n    fn f(l: label) -> i32 = "f"\n}\n'
    )
    code, out = check(tmp_path, bindings, tmp_path / "c.h")
    assert (code, out["incorrect"], out["unchecked"]) == (0, [], []), out


@pytest.mark.parametrize(
    "header, bindings, why",
    [
        (
            "int f(void);\n",
            'extern service C {\n    fn f() -> i32 fails { std.os.Errno } = "f"\n}\n',
            "fails: the header does not say that a negative result sets errno",
        ),
        (
            "typedef struct { int w; } Rect;\nint f(const Rect *r);\n",
            "@repr(C) @derive(Copy)\nstruct Rect { w: i32 }\n"
            'extern service C {\n    fn f(r: gui.Rect) -> i32 = "f"\n}\n',
            "r: gui.Rect is not declared in the files given",
        ),
    ],
    ids=["fails", "namespace"],
)
def test_what_the_header_cannot_say_is_unchecked(tmp_path, header, bindings, why):
    (tmp_path / "h.h").write_text(header)
    code, out = check(tmp_path, bindings, tmp_path / "h.h")
    assert code == 0 and [e["why"] for e in out["unchecked"] if "function" in e] == [why], out


def test_bit_fields_of_a_struct_with_a_keyword_name(tmp_path):
    generated("struct match { int low : 3; };\nint f(struct match *m);\n", tmp_path)
    code, out, _ = cli("check", "case.h", "out/src/bindings.blood", cwd=tmp_path)
    assert (code, names(out["correct"]), out["unchecked"]) == (0, ["C.f", "match"], []), out


def test_a_folder_stands_for_its_files(tmp_path):
    (tmp_path / "x.h").write_text("struct s { int a; };\nint f(struct s *p);\nint g(int a);\n")
    (tmp_path / "src/deep").mkdir(parents=True)
    (tmp_path / "src/types.blood").write_text("namespace x\n\n@repr(C)\npub struct s { a: i64 }\n")
    (tmp_path / "src/deep/calls.blood").write_text(
        "namespace x\n// a comment\nextern service L {\n"
        "    fn f(mut p: s) -> i32\n    @unsafe\n    fn g(a: i32) -> i32\n}\n"
    )
    (tmp_path / "src/notes.txt").write_text("not Blood")
    code, out, _ = cli("check", "x.h", "src", "src/types.blood", cwd=tmp_path)
    where = {names([e])[0]: (kind, e["file"], e["line"]) for kind in ("correct", "incorrect") for e in out[kind]}
    calls = "src/deep/calls.blood"
    assert (code, out["unchecked"]) == (1, [])
    assert where == {
        "L.f": ("incorrect", calls, 4),
        "L.g": ("correct", calls, 6),
        "s": ("incorrect", "src/types.blood", 4),
    }


@pytest.mark.parametrize(
    "literal",
    [
        r'"${ f("\"") }"',
        '"${ f("//") }"',
        '"${ f("${ f("}") }") }"',
        r'"${ f(r"\") }"',
        '"$$${ f("{") }"',
        '"$${"',
        'b"${"',
        '"""\n  he said "hi ${ f("""\n  "\n  """) } \\""" \n  """',
        '"""\n  " } extern service T { fn g(x: f32) }\n  """',
    ],
)
def test_code_and_quotes_inside_a_string(literal, tmp_path):
    (tmp_path / "x.h").write_text("void g(int x);\n")
    text = f'fn a() {{ b({literal}) }}\n{one("fn g(x: i64)")}const Z: str = "}}"\n'
    (tmp_path / "x.blood").write_text(text)
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    found = [(e["function"], e["line"]) for e in out.get("incorrect", [])]
    assert found == [("S.g", 3 + literal.count("\n"))] and not out["correct"] + out["unchecked"], out


RECT = struct("Rect", "w: i32, h: i32")
WIDE = struct("Rect", "w: i64, h: i32")


@pytest.mark.parametrize(
    "blood, expected",
    [
        (  # each name is the one of its own namespace
            "namespace a\n" + RECT + one("fn f(r: Rect)") + "namespace b\n" + WIDE + one("fn g(r: Rect)"),
            {"S.f": "correct", "a.Rect": "correct", "S.g": "incorrect", "b.Rect": "incorrect"},
        ),
        (  # or of the root, or of a namespace inside
            "struct Rect { s: str }\nnamespace a.b\n" + RECT + "namespace a\n" + one("fn f(r: b.Rect)\n fn g(r: Rect)"),
            {"S.f": "correct", "a.b.Rect": "correct", "S.g": "unchecked", ".Rect": "unchecked"},
        ),
        (  # an enum is not the struct of another namespace
            "namespace a\nenum Rect { A }\n" + one("fn f(r: Rect)") + "namespace b\n" + RECT,
            {"S.f": "unchecked", "b.Rect": "correct"},
        ),
        (  # `Rect` may be in a file of `gui` that was not given
            "namespace gui\nnamespace a\n" + one("fn f(r: gui.Rect)\n fn g(r: Rect)") + "namespace b\n" + RECT,
            {"S.f": "unchecked", "S.g": "unchecked", "Rect": "correct"},
        ),
        (  # a `Rect` that no signature uses may be of another library
            "namespace a\n" + RECT + one("fn f(r: Rect)") + "namespace b\n" + struct("Rect", "w: f32, h: i32"),
            {"S.f": "correct", "a.Rect": "correct", "b.Rect": "unchecked"},
        ),
        (  # names that `check` gives a meaning
            "namespace a\nstruct CSize { s: str }\n"
            + WIDE.replace("Rect", "Ctx")
            + one("fn f(r: Ctx)\n fn n(x: std.ffi.CSize)"),
            {"S.f": "incorrect", "a.Ctx": "incorrect", "S.n": "correct"},
        ),
        (  # the `Address` of `generate`, and that of a program
            "namespace a\n"
            + struct("Address", "bits: u64")
            + one("fn p(move x: Address)")
            + "namespace b\nstruct Address { street: str }\n",
            {"S.p": "unchecked"},
        ),
    ],
)
def test_the_same_name_in_two_namespaces(blood, expected, tmp_path):
    c = "struct Rect { int w, h; }; void f(const struct Rect *r); void g(const struct Rect *r); void n(size_t x);"
    report = judge(tmp_path, c + " void p(void *x);", blood)
    assert {name: kind for name, (kind, _) in report.items()} == expected, report


CALLBACK = 'fn f(x: i64)\n @c_symbol("cb"{}) fn cb() -> std.ffi.CFn<fn()>'


@pytest.mark.parametrize(
    "blood, incorrect",
    [
        ("extern service S default S.Live { fn f(x: i64) }", ["S.f"]),
        ("@repr(C,) struct s { x: i64 }", ["s"]),
        (f'extern service S {{ @target(os: r"{"macos" if target.apple() else "linux"}") fn f(x: i64) }}', ["S.f"]),
        (one(CALLBACK.format(",")) + '@c_fn("cb") fn cb() {}', ["S.f"]),
        (one(CALLBACK.format("")) + '@c_fn("cb", signal_safe: true) fn cb() {}', ["S.f"]),
    ],
)
def test_other_ways_to_write_a_declaration(blood, incorrect, tmp_path):
    (tmp_path / "x.h").write_text("struct s { int x; };\nvoid f(int x);\n")
    _, out = check(tmp_path, blood, tmp_path / "x.h")
    assert "error" not in out, out
    assert names(out["incorrect"]) == incorrect and not out["correct"] + out["unchecked"], out


@pytest.mark.parametrize(
    "refused",
    [
        "const LIMIT: i32 = 0x_",
        f"const LIMIT: i32 = {'9' * 5000}",
        f"const HALF = {'9' * 400}",
        r'const NAME: str = "\u{d800}"',
        r'const NAME: str = "\u{110000}"',
        f"struct A {{ a: [u8; {'9' * 5000}] }}",
        "struct namespace { a: i32 }\nstruct B { a: i32 }",
    ],
)
def test_what_blood_refuses_is_no_crash(refused, tmp_path):
    (tmp_path / "x.h").write_text('#define LIMIT 5\n#define HALF 0.5\n#define NAME "?"\nvoid f(int x);\n')
    _, out = check(tmp_path, f"{one('fn f(x: i32)')}{refused}\n", tmp_path / "x.h")
    assert "error" not in out and names(out["correct"]) == ["S.f"], out


def test_a_symbol_in_a_block_string_is_not_the_name(tmp_path):
    report = judge(tmp_path, "void f(int x); void g(long x);", one('fn f(x: i32) = """\n    g\n    """'))
    assert report["S.f"][0] == "unchecked", report


def test_returns_are_read_as_blood_reads_them(tmp_path):
    (tmp_path / "x.h").write_text('#define TEXT "a\\r\\nb"\nvoid f(int x);\n')
    blood = b"// a return alone ends the comment, not the line\rextern service S {\r\n fn f(x: i64)\r\n}\r\n"
    (tmp_path / "x.blood").write_bytes(blood + b'const TEXT: str = "a\r\nb"\r\n')
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    assert ([e["line"] for e in out["incorrect"]], [e["line"] for e in out["correct"]]) == ([2], [4]), out


def test_hidden_files_of_a_folder_are_left_out(tmp_path):
    (tmp_path / "x.h").write_text("void f(int x);\n")
    for name in (".src/x.blood", ".src/.old/x.blood", ".src/.x.blood"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(one("fn f(x: i64)"))
    _, out, _ = cli("check", "x.h", ".src", cwd=tmp_path)
    assert [e["file"] for e in out["incorrect"]] == [".src/x.blood"], out


def test_a_folder_without_blood_files(tmp_path):
    (tmp_path / "x.h").write_text("int f(void);\n")
    (tmp_path / "src").mkdir()
    code, out, _ = cli("check", "x.h", "src", cwd=tmp_path)
    assert (code, out["error"], out["details"]) == (2, "no Blood files in the folder", ["src"])


def test_the_file_that_cannot_be_read_is_named(tmp_path):
    (tmp_path / "x.h").write_text("int f(void);\n")
    (tmp_path / "a.blood").write_text("extern service L {\n    fn f() -> i32\n}\n")
    (tmp_path / "b.blood").write_text("namespace b\nextern service {\n}\n")
    code, out, _ = cli("check", "x.h", "a.blood", "b.blood", cwd=tmp_path)
    assert (code, out["error"]) == (2, "could not read the Blood file")
    assert out["details"][0].startswith("b.blood:2: "), out


CONSTANTS = """#include <stdio.h>
#define LIMIT 5
#define MASK 0xFFFFFFFFu
#define RATIO 1.5f
#define TENTH 0.1f
#define ODD 16777217
#define PI 3.25
#define NAME "a // b"
#define WHERE __LINE__
#define TWICE(x) (2 * (x))
#define EMPTY
#define SUM (LIMIT + 1)
#define FLAG_RW ((1 << 0) | (1 << 2))
#define FLAG_ALL (~0u)
#define MODE_DIR 0755
#define ONE 1
enum { FIRST = -1, SECOND, BIG = 1 << 20 };
struct s { enum { INSIDE = 7 } kind; };
int f(void);
"""


@pytest.mark.parametrize(
    "blood, kind",
    [
        ("LIMIT: i32 = 5", "correct"),
        ("LIMIT: i32 = 6", "incorrect"),
        ("LIMIT = 5", "correct"),
        ("LIMIT: u8 = 0x5u8  // five", "correct"),
        ("LIMIT: i32 = 0b101", "correct"),
        ("MODE_DIR: u32 = 0o755", "correct"),
        ("MODE_DIR: u32 = 0O7_55u32", "correct"),
        ("MODE_DIR: u32 = 0o777", "incorrect"),
        ("MODE_DIR: u32 = 0o700 | 0o055", "correct"),
        ("MODE_DIR: u32 = 0o788", "unchecked"),
        ("LIMIT: i32 = 2 + 3", "correct"),
        ("LIMIT: i32 = 2 * 3 - 1", "correct"),
        ("LIMIT: i32 = 10 / 2", "correct"),
        ("LIMIT: i32 = 11 % 6", "correct"),
        ("LIMIT: i32 = 10 / 0", "unchecked"),
        ("LIMIT: i32 = 1 + 2 * 2", "correct"),
        ("LIMIT: i32 = 2 * 3", "incorrect"),
        ("FIRST: i32 = -7 / 4", "correct"),
        ("FIRST: i32 = -7 % 6", "correct"),
        ("LIMIT: i32 = OTHER", "unchecked"),
        ("MASK: i32 = -1", "correct"),
        ("MASK: i64 = -1", "incorrect"),
        ("MASK: i32 = 0xFFFFFFFF", "unchecked"),  # Blood rejects a literal that does not fit
        ("LIMIT: u8 = 261", "unchecked"),
        ("LIMIT: i32 = 005", "correct"),
        ("LIMIT: i32 = 5\n    | 2", "incorrect"),
        ("LIMIT: usize = 5", "correct"),
        ("LIMIT: usize = 99", "incorrect"),
        ("LIMIT: usize = -1", "unchecked"),
        ("FIRST: isize = -1", "correct"),
        ("FIRST: isize = 1", "incorrect"),
        ("LIMIT: Few = 5", "unchecked"),  # `type Few = u8 where self < 9`
        ("MASK: u32 = 4_294_967_295", "correct"),
        ("RATIO: f32 = 1.5", "correct"),
        ("RATIO: f32 = +1.5", "correct"),
        ("RATIO: f32 = 0x1.8p0", "correct"),
        ("RATIO: f32 = 0x1p4", "incorrect"),
        ("RATIO: f32 = 1.25", "incorrect"),
        ("RATIO: f64 = 1e300", "incorrect"),
        ("RATIO: f32 = std.f32.from_bits(1069547520u32)", "correct"),
        ("RATIO: f32 = std.f32.from_bits(1_069_547_520)", "correct"),
        ("RATIO: f32 = std.f32.from_bits(1073741824u32)", "incorrect"),
        ("RATIO: f32 = std.f32.from_bits(4294967296u32)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(1069547520u64)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(1069547520_u32)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(0x3fc0_0000)", "correct"),
        ("RATIO: f32 = std.f32.from_bits(0X3FC00000u32)", "correct"),
        ("RATIO: f32 = std.f32.from_bits(0x3fc00000u64)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(0x_3fc00000)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(0x3fc00000_u32)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(0x3fc00000_)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(0x3ff8000000000000)", "unchecked"),
        ("TENTH: f32 = 0.1", "correct"),
        ("TENTH: f64 = 0.1", "unchecked"),
        ("ODD: f64 = 16777217.0", "correct"),
        ("ODD: f32 = 16777217.0", "unchecked"),
        ("PI: f64 = 3.25", "correct"),
        ("PI: f64 = 32.5e-1", "correct"),
        ("PI: f64 = 3.2500001", "unchecked"),
        ("PI: f64 = 3.2501", "incorrect"),
        ('NAME: str = "a // b"  // it', "correct"),
        (r'NAME: str = "a \x2f\u{2f} b"', "correct"),
        ('NAME: str = "a"', "incorrect"),
        ('NAME: str = "a ${LIMIT}"', "unchecked"),
        ("PI: f64 = std.f64.from_bits(4614500768194494464u64)", "correct"),
        ("PI: f64 = std.f64.from_bits(4_614_500_768_194_494_464)", "correct"),
        ("PI: f64 = std.f64.from_bits(4611686018427387904u64)", "incorrect"),
        ("PI: f64 = std.f64.from_bits(18446744073709551616u64)", "unchecked"),
        ("PI: f64 = std.f64.from_bits(4614500768194494464u32)", "unchecked"),
        ("PI: f64 = std.f64.from_bits(0x400a000000000000u64)", "correct"),
        ("PI: f64 = std.f64.from_bits(0x1u32)", "unchecked"),
        ("SUM: i32 = 6", "correct"),
        ("FIRST: i32 = -1", "correct"),
        ("SECOND: i32 = 1", "incorrect"),
        ("BIG: i32 = 1048576", "correct"),
        ("BIG: i32 = 1 << 20", "correct"),
        ("BIG: u32 = 1u32 << 20", "correct"),
        ("BIG: i32 = 1 << 19", "incorrect"),
        ("BIG: i32 = 1 << 31", "unchecked"),
        ("BIG: i32 = 1 << 80", "unchecked"),
        ("FLAG_RW: u32 = (1 << 0) | (1 << 2)", "correct"),
        ("FLAG_RW: u32 = (1 << 0) | (1 << 3)", "incorrect"),
        ("FLAG_RW: u32 = (0x07 & 0x05) ^ 0x00", "correct"),
        ("FLAG_ALL: u32 = ~0u32", "correct"),
        ("FLAG_ALL: u32 = -1 as u32", "correct"),
        ("FLAG_ALL: u32 = -2 as u32", "incorrect"),
        ("FLAG_ALL: u32 = (~0) as u32", "correct"),
        ("SECOND: usize = 0 as usize", "correct"),
        ("FIRST: i32 = 0xFFFFFFFF as i32", "correct"),
        ("FIRST: i8 = 255 as i8", "correct"),
        ("ONE: i32 = true as i32", "correct"),
        ("ONE: i32 = false as i32", "incorrect"),
        ("SECOND: u8 = false as u8", "correct"),
        ("SECOND: u8 = true as u8", "incorrect"),
        ("FLAG_RW: u32 = (true as u32) | (1 << 2)", "correct"),
        ("FIRST: i32 = -(true as i32)", "correct"),
        ("ONE: i32 = true + 0", "unchecked"),
        ("FIRST: i32 = -true as i32", "unchecked"),
        ("FLAG_ALL: u8 = -1 as u8", "incorrect"),
        ("LIMIT: i32 = -1 as u32", "unchecked"),
        ("FLAG_ALL: u8 = ~0u32", "unchecked"),
        ("FLAG_RW: u32 = FLAG_READ | FLAG_WRITE", "unchecked"),
        ("INSIDE: u32 = 8", "incorrect"),
        ("WHERE: i32 = 7", "unchecked"),
        ("BUFSIZ: i32 = 3", "unchecked"),  # from stdio.h
        ('PAIRS: [(str, i32); 1] = [("a", 1)]', None),
        ("TWICE: i32 = 2", None),
        ("EMPTY: i32 = 2", None),
        ("OTHER: i32 = 2", None),
    ],
)
def test_constants(blood, kind, tmp_path):
    (tmp_path / "x.h").write_text(CONSTANTS)
    text = f"namespace x\n{one('fn f() -> i32')}\npub const {blood}\nfn g() {{\n    const LIMIT = 9\n}}\n"
    (tmp_path / "x.blood").write_text(text)
    code, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    found = [(k, e["line"]) for k in ("correct", "incorrect", "unchecked") for e in out[k] if "constant" in e]
    assert found == ([(kind, 6)] if kind else []), out
    assert code == (kind == "incorrect")


def test_constants_with_trailing_semicolon(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define PLAIN 42\n"
        "#define COMMENTED 42\n"
        "#define EXPR ((1 << 2) | (1 << 0))\n"
        "#define NEWLINE_SEMI 42\n"
        "#define HEX_VAL 0x2a\n"
        "#define NEG_VAL -7\n"
        '#define TEXT "a;b"\n'
        "#define FIRST_ONE 1\n"
        "#define SECOND_TWO 2\n"
        "#define WRONG 42\n"
        "#define EMPTY 0\n"
        "#define UNTYPED 42\n"
    )
    (tmp_path / "x.blood").write_text(
        "pub const PLAIN: i32 = 42;\n"
        "pub const COMMENTED: i32 = 42; // comment\n"
        "pub const EXPR: i32 = (1 << 2) | (1 << 0);\n"
        "pub const NEWLINE_SEMI: i32 = 42\n"
        ";\n"
        "pub const HEX_VAL: u32 = 0x2a;\n"
        "pub const NEG_VAL: i32 = -7;\n"
        'pub const TEXT: str = "a;b"; // comment with ;\n'
        "const FIRST_ONE: i32 = 1; const SECOND_TWO: i32 = 2;\n"
        "pub const WRONG: i32 = 99;\n"
        "pub const EMPTY: i32 = ;\n"
        "pub const UNTYPED = 42;\n"
    )
    code, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    assert code == 1, out
    assert [e["constant"] for e in out["correct"]] == [
        "PLAIN",
        "COMMENTED",
        "EXPR",
        "NEWLINE_SEMI",
        "HEX_VAL",
        "NEG_VAL",
        "TEXT",
        "FIRST_ONE",
        "SECOND_TWO",
        "UNTYPED",
    ], out
    assert [e["constant"] for e in out["incorrect"]] == ["WRONG"], out
    assert [e["constant"] for e in out["unchecked"]] == ["EMPTY"], out


@pytest.mark.parametrize(
    "blood, expected",
    [
        ("pub const A: i32 = 42;", [("A", 42)]),
        ("pub const A: i32 = 42; // comment", [("A", 42)]),
        ("pub const A: i32 = (1 << 2) | (1 << 0);", [("A", 5)]),
        ("pub const A: i32 = 42\n;", [("A", 42)]),
        ("pub const A: i32 = 42\n    // comment\n;", [("A", 42)]),
        ('pub const S: str = "a;b"; // ;', [("S", "a;b")]),
        ("pub const H: u32 = 0x2a;", [("H", 42)]),
        ("pub const N: i32 = -7;", [("N", -7)]),
        ("pub const A: i32 = 42;\r\n", [("A", 42)]),
        ("const A = 42;", [("A", 42)]),
        ("const A: i32 = 1; const B: i32 = 2;", [("A", 1), ("B", 2)]),
        ("const A: i32 = 1; pub const B: i32 = 2;", [("A", 1), ("B", 2)]),
        ("const A: i32 = 42\n; const B: i32 = 7;", [("A", 42), ("B", 7)]),
        ("const A: i32 = 1; fn f() { const INNER: i32 = 9; } const B: i32 = 2;", [("A", 1), ("B", 2)]),
        ("const A: i32 = ;", [("A", None)]),
        ("const A: i32 = 1; const B: i32 = ;", [("A", 1), ("B", None)]),
        ("const A: i32 = 1 + ;", [("A", None)]),
        ("const A: i32 = { 1; 2 };", [("A", None)]),
        ("const A: i32 = 5;\n    | 2", [("A", 5)]),
        ("const A: i32 = 5\n    | 2;", [("A", 7)]),
    ],
)
def test_source_constants_trailing_semicolon_edges(blood, expected):
    got = [(c.name, c.value) for c in source.constants([blood])]
    assert got == expected


SHIM = """#include <cstdint>
#include <string>
#include <vector>
namespace app {
struct Point { float x, y; };
struct Owner { ~Owner(); int a; };
int helper(int a) { return a; }
}
extern "C" {
int32_t shim_sum(const float *v, int32_t n) { std::vector<float> all(v, v + n); return app::helper(n); }
bool shim_move(app::Point *p, double by);
}
namespace app { extern "C" void shim_name(const std::string &s); }
extern "C" void shim_own(app::Owner o);
int not_c(int a);
"""


@pytest.mark.parametrize(
    "blood, kind",
    [
        ("fn shim_sum(v: std.ffi.Ptr<f32>, n: i32) -> i32", "correct"),
        ("fn shim_sum(v: std.ffi.Ptr<f32>, n: i64) -> i32", "incorrect"),
        ("fn shim_sum(v: std.ffi.Ptr<f32>) -> i32", "incorrect"),
        ("fn shim_move(mut p: Point, by: f64) -> bool", "correct"),
        ("fn shim_move(mut p: Point, by: f32) -> bool", "incorrect"),
        ("fn shim_name(s: std.ffi.CStr)", "unchecked"),
        ("fn shim_own(o: std.ffi.MutPtr<()>)", "unchecked"),
        ("fn not_c(a: i32) -> i32", "unchecked"),
    ],
)
def test_functions_of_a_cpp_file(blood, kind, tmp_path):
    (tmp_path / "shim.cpp").write_text(SHIM)
    (tmp_path / "x.blood").write_text(f"{struct('Point', 'x: f32, y: f32')}\n{one(blood)}")
    _, out, r = cli("check", "shim.cpp", "x.blood", cwd=tmp_path)
    assert "error" not in out, out
    [found] = [k for k in ("correct", "incorrect", "unchecked") for e in out[k] if "function" in e]
    assert found == kind, out


@pytest.mark.parametrize("suffix", ["cpp", "mm"])
def test_enumerators_of_a_cpp_file(suffix, tmp_path):
    (tmp_path / "included.h").write_text("enum { INCLUDED = 5 };\n")
    (tmp_path / f"x.{suffix}").write_text(
        '#include "included.h"\n'
        "enum { LIMIT = 5, NEGATIVE = -7, EXPRESSION = LIMIT + 2, SHADOWED = 5 };\n"
        "#define SHADOWED 9\n"
        "enum Wide : unsigned long long { HUGE = 0xFFFFFFFFFFFFFFFFULL };\n"
        "enum class Scoped { SCOPED = 5 };\n"
        "struct Owner { enum { MEMBER = 5 }; };\n"
        "namespace other { enum { NAMESPACED = 5 }; }\n"
        'extern "C" { enum { LINKED = 5 }; }\n'
        'namespace other { extern "C" { enum { NS_LINKED = 5 }; } }\n'
        "#define MACRO 5\n"
        'extern "C" int g(int a);\n'
    )
    (tmp_path / "x.blood").write_text(
        "const LIMIT: i32 = 6\nconst NEGATIVE: i32 = -7\n"
        "const EXPRESSION: i32 = 3 + 4\nconst HUGE: u64 = 18446744073709551615\n"
        "const SCOPED: i32 = 6\nconst MEMBER: i32 = 6\n"
        "const NAMESPACED: i32 = 6\nconst MACRO: i32 = 6\n"
        "const LINKED: i32 = 6\nconst NS_LINKED: i32 = 6\n"
        "const SHADOWED: i32 = 9\nconst INCLUDED: i32 = 6\n" + one("fn g(a: i32) -> i32")
    )
    code, out, _ = cli("check", f"x.{suffix}", "x.blood", cwd=tmp_path)
    assert code == 1, out
    assert [e["constant"] for e in out["incorrect"]] == ["LIMIT", "LINKED"], out
    assert out["incorrect"][0]["differences"] == ["Blood has 6, C has 5"], out
    assert [e["constant"] for e in out["correct"] if "constant" in e] == [
        "NEGATIVE",
        "EXPRESSION",
        "HUGE",
        "SHADOWED",
    ], out
    unchecked = [e["constant"] for e in out["unchecked"]]
    assert unchecked == ["NAMESPACED", "MACRO", "NS_LINKED", "INCLUDED"], out
    assert any(e.get("function") == "S.g" for e in out["correct"]), out


def test_enumerators_of_an_objective_c_file(tmp_path):
    source = "@class Name;\nenum { LIMIT = 5, MATCH = 7 };\n#define SAME 1\n#define OTHER 2\nint g(int a);\n"
    (tmp_path / "x.m").write_text(source)
    constants = "const LIMIT: i32 = 6\nconst MATCH: i32 = 7\nconst SAME: i32 = 1\nconst OTHER: i32 = 1\n"
    (tmp_path / "x.blood").write_text(constants + one("fn g(a: i32) -> i32"))
    code, out, _ = cli("check", "x.m", "x.blood", cwd=tmp_path)
    assert code == 1, out
    assert [e["constant"] for e in out["incorrect"]] == ["LIMIT"], out
    assert [e["constant"] for e in out["correct"] if "constant" in e] == ["MATCH", "SAME"], out
    assert [e["constant"] for e in out["unchecked"]] == ["OTHER"], out


def test_a_c_file_defines_what_it_declares(tmp_path):
    (tmp_path / "x.c").write_text("int f(int a) { return a; }\nstatic int g(int a) { return a; }\nint h(int);\n")
    out = judge_file(tmp_path, "x.c", "fn f(a: i32) -> i32\n fn g(a: i32) -> i32\n fn h(a: i32) -> i32")
    assert (names(out["correct"]), names(out["incorrect"])) == (["S.f", "S.h"], ["S.g"]), out


def test_an_objective_c_file(tmp_path):
    (tmp_path / "x.mm").write_text('extern "C" int f(int a) { return a; }\n@interface A\n- (int)f:(long)a;\n@end\n')
    out = judge_file(tmp_path, "x.mm", "fn f(a: i64) -> i32")
    assert names(out["incorrect"]) == ["S.f"], out


S = struct("S", "a: i32")
OBJC = "@interface A @end\n"
NO_COPY = "S() = default; S(const S &) = delete;"
MOVE_ONLY = "S() = default; S(const S &) = delete; S(S &&) = default;"
NO_MAKER = "S() = default; S &operator=(S &&) = default;"  # it deletes the implicit copy
TEMPLATE = f"template <class T> struct V {{ {NO_COPY.replace('S', 'V')} T a; }};"
NO_COPY_T = f"struct T {{ {NO_COPY.replace('S', 'T')} int a; }};"


@pytest.mark.parametrize(
    "file, c, blood, kind",
    [
        # C++ passes by address what it cannot copy, and `is_pod` does not tell.
        ("x.cpp", f'struct S {{ {NO_COPY} int a; }}; extern "C" int f(S s);', "fn f(move s: S) -> i32", "unchecked"),
        ("x.cpp", f'struct S {{ {NO_COPY} int a; }}; extern "C" S f();', "fn f() -> S", "unchecked"),
        ("x.cpp", f'struct S {{ {NO_MAKER} int a; }}; extern "C" int f(S s);', "fn f(move s: S) -> i32", "unchecked"),
        ("x.cpp", f'struct S {{ {MOVE_ONLY} int a; }}; extern "C" int f(S s);', "fn f(move s: S) -> i32", "unchecked"),
        (
            "x.cpp",
            f'{NO_COPY_T} struct S {{ struct {{ T t; }}; }}; extern "C" void f(S s) {{}}',
            "fn f(move s: S)",
            "unchecked",
        ),
        (
            "x.cpp",
            f'{NO_COPY_T} template <class U> struct V {{ U a; }}; extern "C" void f(V<T> s) {{}}',
            "fn f(move s: S)",
            "unchecked",
        ),
        (
            "x.cpp",
            f'{TEMPLATE} struct W {{ V<int> a[1]; }}; extern "C" int f(W);',
            "fn f(move s: S) -> i32",
            "unchecked",
        ),
        # The same in a callback.
        (
            "x.cpp",
            'struct S { ~S(); int a; }; extern "C" void f(void (*g)(S));',
            f"fn f(g: {CFN.format('move S')})",
            "unchecked",
        ),
        (
            "x.cpp",
            'struct S { int a; }; extern "C" void f(void (*g)(S &));',
            f"fn f(g: {CFN.format('mut S')})",
            "unchecked",
        ),
        (
            "x.cpp",
            'struct S { int a; }; extern "C" void f(void (*g)(S));',
            f"fn f(g: {CFN.format('move S')})",
            "correct",
        ),
        ("x.c", "struct t { int a; }; void f(void (*g)(struct t)) {}", f"fn f(g: {CFN.format('i32')})", "correct"),
        ("x.c", "struct t { int a; }; void f(void (*g)(struct t)) {}", f"fn f(g: {CFN.format('i64')})", "incorrect"),
        # Addresses that are not pointers of C.
        ("x.cpp", 'struct T { int &a; }; extern "C" void f(T *t);', "fn f(mut t: P)", "unchecked"),
        ("x.cpp", 'struct T; extern "C" void f(int T::*p);', "fn f(p: std.ffi.MutPtr<()>)", "unchecked"),
        ("x.cpp", 'extern "C" void f(decltype(nullptr) p);', "fn f(p: std.ffi.MutPtr<()>)", "unchecked"),
        # Objective-C objects are pointers.
        ("x.mm", OBJC + 'extern "C" id f(id a);', "fn f(a: std.ffi.MutPtr<()>) -> std.ffi.MutPtr<()>", "correct"),
        ("x.mm", OBJC + 'extern "C" A *f(id a, Class b);', "fn f(a: H, b: u64) -> Option<H>", "correct"),
        ("x.m", OBJC + "void f(A **a);", "fn f(mut a: Option<std.ffi.MutPtr<()>>)", "correct"),
        ("x.m", OBJC + "void f(A *a);", "fn f(a: i32)", "incorrect"),
        ("x.m", OBJC + "void f(A *a);", "fn f(a: std.ffi.CStr)", "incorrect"),
        # Without values, only the type of an enum tells its sign.
        ("x.cpp", 'enum class id : unsigned {}; extern "C" id f(id a);', "fn f(a: u32) -> u32", "correct"),
        ("x.cpp", 'enum class id : unsigned {}; extern "C" id f(id a);', "fn f(a: i32) -> i32", "incorrect"),
        ("x.cpp", 'enum id {}; extern "C" id f(id a);', "fn f(a: i32) -> i32", "unchecked"),
        ("x.cpp", 'enum id {}; extern "C" id f(id a);', "fn f(a: u32) -> u32", "correct"),
        ("x.cpp", 'enum id {}; extern "C" id f(id a);', "fn f(a: i16) -> u32", "incorrect"),
        ("x.cpp", 'enum class id : char16_t {}; extern "C" void f(id a);', "fn f(a: i16)", "unchecked"),
        ("x.cpp", 'enum class id : short; extern "C" void f(id a);', "fn f(a: u16)", "incorrect"),
        ("x.h", "typedef unsigned char u8; enum e : u8 { A = 200 }; void f(enum e a);", "fn f(a: u8)", "correct"),
        ("x.h", "typedef unsigned char u8; enum e : u8 { A = 200 }; void f(enum e a);", "fn f(a: i8)", "incorrect"),
        # Functions that no other file can call by this name.
        ("x.c", "static int f(int a);\nint f(int a) { return a; }", "fn f(a: i32) -> i32", "incorrect"),
        ("x.cpp", 'extern "C" int f(int a) = delete;', "fn f(a: i32) -> i32", "unchecked"),
        ("x.C", "int f(int a) { return a; }", "fn f(a: i32) -> i32", "unchecked"),
        ("x.c++", 'extern "C" int f(int a) { return a; }', "fn f(a: i32) -> i32", "correct"),
    ],
)
def test_what_c_does_not_have(file, c, blood, kind, tmp_path):
    (tmp_path / file).write_text(c)
    (tmp_path / "x.blood").write_text(HANDLE + S + struct("P", "a: std.ffi.MutPtr<i32>") + one(blood))
    _, out, _ = cli("check", file, "x.blood", cwd=tmp_path)
    assert "error" not in out, out
    assert [k for k in ("correct", "incorrect", "unchecked") if any(e.get("function") for e in out[k])] == [kind], out


@pytest.mark.parametrize(
    "c, args, kind",
    [
        ("namespace a { struct S { int a; }; }", [], "correct"),
        ("namespace a { struct S { float a; }; }", [], "incorrect"),
        ("namespace a { class T { int a; }; }", ["--struct", "S=T"], "correct"),
        ("namespace a { struct S { int a; }; } namespace b { struct S { float a; }; }", [], "unchecked"),
        (
            "namespace a { typedef struct { int a; } S; } namespace b { typedef struct { float a; } S; }",
            [],
            "unchecked",
        ),
    ],
)
def test_structs_in_namespaces(c, args, kind, tmp_path):
    (tmp_path / "x.cpp").write_text(c)
    (tmp_path / "x.blood").write_text(S)
    _, out, _ = cli("check", "x.cpp", "x.blood", *args, cwd=tmp_path)
    assert "error" not in out, out
    assert names(out[kind]) == ["S"], out


def judge_file(tmp_path, name, blood):
    (tmp_path / "x.blood").write_text(one(blood))
    return cli("check", name, "x.blood", cwd=tmp_path)[1]


def test_generate_does_not_read_cpp(tmp_path):
    (tmp_path / "x.hpp").write_text("int f(int a);\n")
    code, out, _ = cli("generate", "x.hpp", "--name", "x", "-o", "out", cwd=tmp_path)
    assert (code, out["error"]) == (2, "not a C header")


def test_only_constants_at_the_top_and_for_this_system(tmp_path):
    (tmp_path / "x.h").write_text("#define A 1\n#define B 1\n#define C 1\n#define D 1\n#define E 1\n")
    (tmp_path / "x.blood").write_text(
        """@target(os: "macos")
pub const A: i32 = 2
@target(os: "linux")
pub const B: i32 = 2
fn f() -> i32 { const C = 2
    C }
const PAIR: (i32, i32) = (1, 2)
const D: i32 = 2
fn broken( {
const E: i32 = 2
"""
    )
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    this = "A" if target.apple() else "B"
    assert [e["constant"] for e in out["incorrect"]] == [this, "D"], out


@pytest.mark.parametrize("platform, system", [("linux", "linux"), ("darwin", "macos")])
def test_the_target_is_the_system_of_the_headers(platform, system, monkeypatch):
    monkeypatch.setattr(sys, "platform", platform)
    text = "".join(
        f'@target(os = "{os}") extern service {os} {{ fn f() }}\n@target(os = "{os}") const {os}: i32 = 1\n'
        for os in ("linux", "macos")
    )
    assert [f.name for f in source.read([text])[0]] == [f"{system}.f"]
    assert [c.name for c in source.constants([text])] == [system]


@pytest.mark.parametrize(
    "before",
    [
        "fn f(os: str) {}",
        'extern service L {\n    @target(os: "macos")\n    fn f() -> i32 = "f"\n}',
        'fn f() -> str { g("${h("{")}") }',
        r'fn f() -> str { g("${h("\"")}") }',
    ],
)
def test_no_code_hides_the_constant_after_it(before, tmp_path):
    (tmp_path / "x.h").write_text("#define LIMIT 5\n")
    (tmp_path / "x.blood").write_text(f"{before}\npub const LIMIT: i32 = 6\n")
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    assert [e["constant"] for e in out.get("incorrect", [])] == ["LIMIT"], out


def test_the_macros_of_a_source_file_are_its_own(tmp_path):
    (tmp_path / "x.h").write_text("#define SIDE 2\n")
    (tmp_path / "x.c").write_text('#include "x.h"\n#define ROOM 64\nint f(void) { return ROOM; }\n')
    (tmp_path / "x.blood").write_text(one("fn f() -> i32") + "const ROOM: i32 = 128\nconst SIDE: i32 = 3\n")
    code, out, _ = cli("check", "x.c", "x.blood", cwd=tmp_path)
    assert (code, [e["constant"] for e in out["unchecked"]]) == (0, ["ROOM", "SIDE"]), out


def test_unknown_symbol_suggests_close_match(tmp_path):
    (tmp_path / "x.h").write_text("int window_open(int a);\n")
    (tmp_path / "x.blood").write_text('extern service L { fn open(a: i32) -> i32 = "windw_open" }\n')
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    reasons = [e["why"] for e in out["unchecked"]]
    assert any("windw_open" in r and "did you mean window_open?" in r for r in reasons), out


def test_unknown_symbol_names_variable_or_macro(tmp_path):
    (tmp_path / "x.h").write_text(
        "extern int counter;\nint add_impl(int a, int b);\n#define add(a, b) add_impl(a, b)\n"
    )
    (tmp_path / "x.blood").write_text(
        "extern service L {\n    fn counter() -> i32\n    fn add(a: i32, b: i32) -> i32\n}\n"
    )
    code, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    assert (code, out["correct"], out["incorrect"]) == (0, [], []), out
    reasons = {e["function"]: e["why"] for e in out["unchecked"]}
    assert reasons["L.counter"] == "the header declares no function with the symbol counter: it is a variable", out
    assert reasons["L.add"] == "the header declares no function with the symbol add: it is a macro", out


ASM = "_" if target.apple() else ""


@pytest.mark.parametrize("file", ["x.h", "x.cpp"])
@pytest.mark.parametrize(
    "header",
    [
        f'int f(void);\nint f(void) __asm__("{ASM}g");\n',
        f'int f(void) __asm__("{ASM}g");\nint f(void);\n',
        f"int f(void);\n#pragma redefine_extname f {ASM}g\n",
        f"#pragma redefine_extname f {ASM}g\nint f(void);\n",
    ],
)
def test_asm_renames_every_declaration_of_a_function(header, file, tmp_path):
    if file == "x.cpp":
        if header.endswith(f"f {ASM}g\n"):
            pytest.skip("C++ does not apply the pragma to an earlier declaration as C does")
        header = f'extern "C" {{\n{header}}}\n'
    (tmp_path / file).write_text(header)
    blood = one('fn f() -> i32\n    fn g() -> i32 = "g"')
    _, out = check(tmp_path, blood, tmp_path / file)
    assert (names(out["correct"]), names(out["unchecked"])) == (["S.g"], ["S.f"]), out
    assert "C calls g instead" in out["unchecked"][0]["why"], out


def test_a_static_wrapper_does_not_hide_the_function_it_wraps(tmp_path):
    (tmp_path / "x.h").write_text(
        f'extern int real(int a) __asm__("{ASM}f");\nstatic inline int f(int a) {{ return real(a); }}\n'
    )
    _, out = check(tmp_path, one("fn f(a: i32) -> i32"), tmp_path / "x.h")
    assert names(out["correct"]) == ["S.f"] and not out["incorrect"] + out["unchecked"], out


def test_std_reads_newer_c_and_cpp(tmp_path):
    (tmp_path / "x.cpp").write_text(
        "#include <concepts>\ntemplate <std::integral T> consteval T one() { return 1; }\n"
        'extern "C" int f(const char8_t *s, char8_t c, char16_t d, char32_t e, wchar_t w);\n'
    )
    wide = "u32" if target.arm() and not target.apple() else "i32"
    good = one(f"fn f(s: std.ffi.CStr, c: u8, d: u16, e: u32, w: {wide}) -> i32")
    code, out = check(tmp_path, good, tmp_path / "x.cpp")
    assert (code, out["error"]) == (2, "clang could not parse the header"), out
    _, out = check(tmp_path, good, tmp_path / "x.cpp", "--std", "c++20")
    assert names(out["correct"]) == ["S.f"], out
    _, out = check(tmp_path, one("fn f(s: std.ffi.CStr, c: i8, d: i16, e: u64, w: i16) -> i32"),
                   tmp_path / "x.cpp", "--std=c++20")  # fmt: skip
    assert [len(e["differences"]) for e in out["incorrect"]] == [4], out
    (tmp_path / "x.h").write_text("bool f(void);\n")
    _, out = check(tmp_path, one("fn f() -> bool"), tmp_path / "x.h", "--std=c2x")
    assert names(out["correct"]) == ["S.f"], out


@pytest.mark.parametrize("file, std", [("x.h", "c++20"), ("x.cpp", "c11"), ("x.h", "none")])
def test_std_of_another_language_is_an_error(file, std, tmp_path):
    (tmp_path / file).write_text("int f(void);\n")
    code, out = check(tmp_path, one("fn f() -> i32"), tmp_path / file, f"--std={std}")
    assert (code, out["error"]) == (2, "clang could not parse the header"), out


@pytest.mark.parametrize("own", [True, False])
@pytest.mark.parametrize("file", ["x.h", "x.cpp"])
def test_another_name_for_a_symbol_does_not_hide_its_function(own, file, tmp_path):
    lines = ["long f(long a);", f'int f_narrow(int a) __asm__("{ASM}f");']
    header = "".join(f'extern "C" {x}\n' if file == "x.cpp" else f"{x}\n" for x in lines[:: 1 if own else -1])
    (tmp_path / file).write_text(header)
    _, out = check(tmp_path, one("fn f(a: i32) -> i32"), tmp_path / file)
    assert names(out["incorrect"]) == ["S.f"] and not out["correct"], out


@pytest.mark.parametrize(
    "header",
    [
        "namespace a { struct s { unsigned x:3, y:5, z:24; }; }\n"
        "namespace b { struct s { unsigned x:4, y:4, z:24; }; }\n"
        'extern "C" { void f(a::s *p); void g(b::s *p); }\n',
        "struct A { struct s { unsigned x:3, y:5, z:24; }; };\n"
        "struct B { struct s { unsigned x:4, y:4, z:24; }; };\n"
        'extern "C" { void f(A::s *p); void g(B::s *p); }\n',
    ],
)
def test_bit_fields_of_records_with_the_same_name_are_not_correct(header, tmp_path):
    (tmp_path / "one.h").write_text("struct s { unsigned x:3, y:5, z:24; };\nvoid f(struct s *p);\n")
    code, out, _ = cli("generate", "one.h", "--name", "x", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    (tmp_path / "x.cpp").write_text(header)
    _, out, _ = cli("check", "x.cpp", "out/src/bindings.blood", cwd=tmp_path)
    assert not out["correct"], out


@pytest.mark.parametrize(
    "header, blood",
    [
        (
            "#define TWO(n) struct n { struct { long k; int a; } *x; struct { long k; float a; } *y; };\n"
            "TWO(t) void f(struct t *p);\n",
            struct("s", "k: i64, a: i32") + struct("t", "x: std.ffi.Ptr<s>, y: std.ffi.Ptr<s>") + one("fn f(mut p: t)"),
        ),
        (
            "void g(struct s { long k; int a; } *x);\nstruct s { long k; float a; };\nvoid h(struct s *x);\n",
            struct("mine", "k: i64, a: i32") + one("fn g(mut x: mine)\n    fn h(mut x: mine)"),
        ),
    ],
)
def test_records_that_clang_spells_alike_are_each_compared(header, blood, tmp_path):
    (tmp_path / "x.h").write_text(header)
    _, out = check(tmp_path, blood, tmp_path / "x.h")
    assert names(out["incorrect"]) and not {"s", "mine"} & set(names(out["correct"])), out


def test_a_name_declared_again_without_a_definition_is_no_other_record(tmp_path):
    (tmp_path / "x.cpp").write_text(
        "namespace gfx { struct vec2 { float x, y; }; }\nnamespace audio { struct vec2; }\n"
        "namespace ui { struct vec2 { double x, y; }; }\n"
        'extern "C" float len(gfx::vec2 v);\n'
    )
    _, out = check(tmp_path, struct("vec2", "x: f32, y: f32") + one("fn len(move v: vec2) -> f32"), tmp_path / "x.cpp")
    assert names(out["correct"]) == ["S.len", "vec2"], out


def test_a_struct_of_one_cpp_character_is_passed_as_it(tmp_path):
    (tmp_path / "x.cpp").write_text('struct w { char32_t c; };\nextern "C" w f(w x);\n')
    _, out = check(tmp_path, one("fn f(x: u32) -> u32"), tmp_path / "x.cpp")
    assert names(out["correct"]) == ["S.f"], out


def test_a_typed_alias_of_a_variadic_function_is_compared_as_declared(tmp_path):
    (tmp_path / "x.h").write_text(f'int f(const char *s, ...);\nint f_d(const char *s, double d) __asm__("{ASM}f");\n')
    blood = one('fn f_d(s: std.ffi.CStr, d: f64) -> i32 = "f"')
    _, out = check(tmp_path, blood, tmp_path / "x.h")
    assert names(out["correct"]) == ["S.f_d"], out


@needs_blood
def test_verify_compares_an_alias_with_its_own_declaration(tmp_path):
    (tmp_path / "x.h").write_text(f'long f(long a);\nint f_narrow(int a) __asm__("{ASM}f");\n')
    code, out, _ = cli("generate", "x.h", "--name", "x", "--allow", "f_*", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out


CPP_CONSTANTS = r"""#include <numbers>
#define INT 5
#define MASK 0xFFFFFFFFu
#define HALF 0.5f
#define TEXT "hi"
#define OPEN {
#define GONE 4
#undef GONE
#define HERE __LINE__
#define ALIAS ns::SPACE
#define SELF SELF
constexpr int SELF = 16;
constexpr unsigned long long BIG = 18446744073709551615ull;
constexpr signed char SMALL = -1;
const int PLAIN = 9;
int changes = 3;
extern const int ELSEWHERE;
struct Converts { constexpr operator int() const { return 2; } };
constexpr Converts CONVERTS{};
enum Color { RED = 1, BLUE = -2 };
enum class Scoped { SCOPED = 1 };
struct Holder { static constexpr int MEMBER = 1; };
constexpr int Holder::MEMBER;
constexpr int OVER = 1;
#define OVER 2
namespace ns { enum { WRAPPED = 3 }; }
#define WRAPPED WRAPPED
#define UNDONE 1
#undef UNDONE
namespace ns { constexpr int UNDONE = 8; }
#define PAIR 1, 2
namespace ns { constexpr int SPACE = 11; enum { ENUMERATOR = 12 }; constexpr int TWICE = 1; }
namespace other { constexpr int TWICE = 2; }
namespace { constexpr int HIDDEN = 14; }
extern "C" { constexpr int LINKED = 15; enum { LATER = 1 }; }
"""
# name -> (type, value, the value is one of a namespace, which may not be the one that Blood means)
CPP_VALUES = {
    "INT": ("i32", 5), "MASK": ("u32", 4294967295), "HALF": ("f32", 0.5), "TEXT": ("str", '"hi"'),
    "ALIAS": ("i32", 11), "SELF": ("i32", 16), "BIG": ("u64", 18446744073709551615), "SMALL": ("i8", -1),
    "PLAIN": ("i32", 9), "RED": ("i32", 1), "BLUE": ("i32", -2), "HIDDEN": ("i32", 14), "LINKED": ("i32", 15),
    "SPACE": ("i32", 11), "ENUMERATOR": ("i32", 12), "OVER": ("i32", 2), "WRAPPED": ("i32", 3), "UNDONE": ("i32", 8),
    "LATER": ("i32", 1),
}  # fmt: skip
CPP_UNKNOWN = ["OPEN", "GONE", "HERE", "ELSEWHERE", "CONVERTS", "TWICE", "PAIR"]
CPP_IGNORED = ["changes", "SCOPED", "MEMBER", "pi"]


def cpp_check(tmp_path, file, values):
    (tmp_path / file).write_text(CPP_CONSTANTS)
    text = "".join(f"const {name}: {kind} = {value}\n" for name, (kind, value) in values.items())
    (tmp_path / "x.blood").write_text(text + "".join(f"const {n}: i32 = 1\n" for n in CPP_UNKNOWN + CPP_IGNORED))
    out = cli("check", file, "x.blood", "--std=c++20", cwd=tmp_path)[1]
    return {kind: sorted(e["constant"] for e in out[kind]) for kind in ("correct", "incorrect", "unchecked")}


@pytest.mark.parametrize("file", ["x.hpp", "x.cpp", "x.mm"])
def test_constants_of_cpp(file, tmp_path):
    found = cpp_check(tmp_path, file, CPP_VALUES)
    assert found == {"correct": sorted(CPP_VALUES), "incorrect": [], "unchecked": sorted(CPP_UNKNOWN)}


@pytest.mark.parametrize("file", ["x.hpp", "x.cpp"])
def test_other_values_of_cpp_constants_are_not_correct(file, tmp_path):
    values = {n: (kind, '"no"' if kind == "str" else 7) for n, (kind, _) in CPP_VALUES.items()}
    # A source file has its own constants, except enumerators; a header may have others of that name in a namespace.
    sure = sorted(set(CPP_VALUES) - {"SPACE", "ENUMERATOR", "WRAPPED", "UNDONE"})
    sure = sure if file == "x.hpp" else ["BLUE", "LATER", "RED"]
    found = cpp_check(tmp_path, file, values)
    assert (found["correct"], found["incorrect"]) == ([], sure)


def test_cpp_that_cannot_evaluate_constants(tmp_path):
    (tmp_path / "x.hpp").write_text("#define A 1\n")
    (tmp_path / "x.blood").write_text("const A: i32 = 1\n")
    code, out, _ = cli("check", "x.hpp", "x.blood", "--std=c++98", cwd=tmp_path)
    assert (code, [e["constant"] for e in out["unchecked"]]) == (0, ["A"]), out


@pytest.mark.parametrize("file", ["x.h", "x.cpp"])
@pytest.mark.parametrize("first", [True, False])
def test_two_types_for_one_asm_symbol_are_not_correct(file, first, tmp_path):
    lines = [f'int a(int x) __asm__("{ASM}f");', f'long b(long x) __asm__("{ASM}f");'][:: 1 if first else -1]
    (tmp_path / file).write_text("".join(f"{x}\n" for x in lines))
    _, out = check(tmp_path, one('fn f(x: i32) -> i32\n    fn a(x: i32) -> i32 = "f"'), tmp_path / file)
    assert (names(out["correct"]), names(out["unchecked"])) == (["S.a"], ["S.f"]), out
    assert "different types" in out["unchecked"][0]["why"], out


def test_one_name_in_two_namespaces_for_one_asm_symbol(tmp_path):
    (tmp_path / "x.cpp").write_text(
        f'namespace p {{ int g(int) __asm__("{ASM}f"); }}\nnamespace q {{ long g(long) __asm__("{ASM}f"); }}\n'
    )
    _, out = check(tmp_path, one('fn g(x: i32) -> i32 = "f"'), tmp_path / "x.cpp")
    assert names(out["unchecked"]) == ["S.g"] and not out["correct"], out


def test_one_type_twice_for_one_asm_symbol(tmp_path):
    (tmp_path / "x.cpp").write_text(f'int a(int) __asm__("{ASM}f");\nint b(int y) noexcept __asm__("{ASM}f");\n')
    _, out = check(tmp_path, one("fn f(x: i32) -> i32"), tmp_path / "x.cpp")
    assert names(out["correct"]) == ["S.f"], out


def test_cpp_constants_beside_short_macros_and_member_definitions(tmp_path):
    (tmp_path / "x.hpp").write_text(
        "#define T 1\n#define P 2\n#define kind 3\n#define v 4\n#define k 7\nconstexpr int MEMBER = 5;\n"
        "struct S { static constexpr int MEMBER = 6; };\nconstexpr int S::MEMBER;\n"
    )
    (tmp_path / "x.blood").write_text("const MEMBER: i32 = 5\nconst T: i32 = 1\n")
    out = cli("check", "x.hpp", "x.blood", cwd=tmp_path)[1]
    assert sorted(e["constant"] for e in out["correct"]) == ["MEMBER", "T"], out


def test_a_macro_that_opens_a_bracket_does_not_reach_the_next_constant(tmp_path):
    (tmp_path / "x.hpp").write_text("#define OPEN {\n#define AFTER 2\n")
    (tmp_path / "x.blood").write_text("const OPEN: i32 = 1\nconst AFTER: i32 = 2\n")
    out = cli("check", "x.hpp", "x.blood", cwd=tmp_path)[1]
    assert [e["constant"] for e in out["correct"]] == ["AFTER"], out


def test_a_static_alias_does_not_compete_for_its_symbol(tmp_path):
    (tmp_path / "x.h").write_text(f'int a(int) __asm__("{ASM}f");\nstatic long b(long) __asm__("{ASM}f");\n')
    _, out = check(tmp_path, one("fn f(a: i32) -> i32"), tmp_path / "x.h")
    assert names(out["correct"]) == ["S.f"], out


def test_blood_enum_reports_enum_not_missing_declaration(tmp_path):
    (tmp_path / "x.h").write_text("enum color { RED, GREEN };\nint paint(enum color c);\nint draw(int m);\n")
    bindings = (
        "pub enum Color { Red, Green }\n"
        "extern service L {\n    fn paint(c: Color) -> i32\n    fn draw(m: Missing) -> i32\n}\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (code, out["correct"], out["incorrect"]) == (0, [], []), out
    reasons = {e["function"]: e["why"] for e in out["unchecked"]}
    assert "without an integer @repr" in reasons["L.paint"], out
    assert reasons["L.draw"] == "m: Missing is not declared in the files given", out


def test_blood_enum_compared_in_signature_and_with_struct_flag(tmp_path):
    (tmp_path / "x.h").write_text(
        "enum color { RED = 0, GREEN = 2 };\n"
        "typedef enum { FLAG_A = 1, FLAG_B = 4 } flag_t;\n"
        "int paint(enum color c);\n"
        "int apply(flag_t f);\n"
    )
    ok_bindings = (
        "@repr(i32) @derive(Copy)\npub enum Color { Red = 0, Green = 2 }\n"
        "@repr(i32) @derive(Copy)\npub enum Flag { A = 1, B = 4 }\n"
        "extern service L {\n    fn paint(c: Color) -> i32\n    fn apply(f: Flag) -> i32\n}\n"
    )
    code, out = check(tmp_path, ok_bindings, tmp_path / "x.h")
    assert (code, names(out["correct"]), out["incorrect"], out["unchecked"]) == (0, ["L.paint", "L.apply"], [], []), out

    # Wrong variant discriminant
    bad_val = (
        "@repr(i32) @derive(Copy)\npub enum Color { Red = 0, Green = 1 }\n"
        "extern service L { fn paint(c: Color) -> i32 }\n"
    )
    code, out = check(tmp_path, bad_val, tmp_path / "x.h")
    assert code == 1 and names(out["incorrect"]) == ["L.paint"], out
    assert "Green is 1 in Blood, GREEN is 2 in C" in out["incorrect"][0]["differences"][0], out

    # Wrong @repr width
    bad_width = (
        "@repr(u8) @derive(Copy)\npub enum Color { Red = 0, Green = 2 }\n"
        "extern service L { fn paint(c: Color) -> i32 }\n"
    )
    code, out = check(tmp_path, bad_width, tmp_path / "x.h")
    assert code == 1 and names(out["incorrect"]) == ["L.paint"], out
    assert "@repr(u8)" in out["incorrect"][0]["differences"][0], out

    # Uncomparable enums (payload variant and non-literal discriminant) stay unchecked
    uncomparable = (
        "@repr(i32)\npub enum Payload { One(i32), Two }\n"
        "@repr(i32)\npub enum Expr { Red = OTHER, Green = 2 }\n"
        "extern service L {\n    fn paint(c: Payload) -> i32\n    fn apply(f: Expr) -> i32\n}\n"
    )
    code, out = check(tmp_path, uncomparable, tmp_path / "x.h")
    assert (code, out["correct"], out["incorrect"], names(out["unchecked"])) == (0, [], [], ["L.paint", "L.apply"]), out

    # Standalone --struct BloodEnum=CEnum
    (tmp_path / "only_enum.blood").write_text("@repr(i32)\npub enum Color { Red = 0, Green = 2 }\n")
    code, out, _ = cli("check", "x.h", "only_enum.blood", "--struct", "Color=enum color", cwd=tmp_path)
    assert code == 0 and [e["enum"] for e in out["correct"]] == ["Color"], out
    (tmp_path / "bad_enum.blood").write_text("@repr(i32)\npub enum Color { Red = 0, Green = 1 }\n")
    code, out, _ = cli("check", "x.h", "bad_enum.blood", "--struct", "Color=color", cwd=tmp_path)
    assert code == 1 and [e["enum"] for e in out["incorrect"]] == ["Color"], out


def test_overflowing_from_bits_enum_discriminant(tmp_path):
    (tmp_path / "x.h").write_text("enum color { RED };\nint paint(enum color c);\n")
    bindings = (
        "@repr(i32)\npub enum Color { Red = std.f32.from_bits(4294967296u32) }\n"
        "extern service L { fn paint(c: Color) -> i32 }\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert code == 0 and names(out["unchecked"]) == ["L.paint"], out
    assert "non-literal discriminant" in out["unchecked"][0]["why"], out


def test_oversized_opaque_buffer_behind_pointer(tmp_path):
    c = (
        "typedef struct { char opaque[80]; } actions_t;\n"
        "typedef union { char __size[40]; long __align; } mutex_t;\n"
        "int actions_init(actions_t *a);\n"
        "int actions_use(const actions_t *a);\n"
        "int mutex_init(mutex_t *m);\n"
    )
    blood = (
        struct("Actions", "words: [u64; 12]")
        + "pub struct Wrapper { raw: Actions }\n"
        + struct("Mutex", "words: [u64; 8]")
        + one(
            "fn actions_init(mut a: Actions) -> i32\n"
            "    fn actions_use(a: Option<Actions>) -> i32\n"
            "    fn mutex_init(m: std.ffi.MutPtr<Mutex>) -> i32"
        )
    )
    (tmp_path / "case.h").write_text(c)
    code, out = check(tmp_path, blood, tmp_path / "case.h")
    assert (code, out["ok"], out["incorrect"], out["unchecked"]) == (0, True, [], []), out
    notes = {e.get("function") or e["struct"]: e.get("not_stated", []) for e in out["correct"]}
    assert set(notes) == {"S.actions_init", "S.actions_use", "S.mutex_init", "Actions", "Mutex"}
    assert any("opaque buffer" in note for note in notes["S.actions_init"]), notes
    assert any("opaque buffer" in note for note in notes["Actions"]), notes
    assert any("opaque buffer" in note for note in notes["S.mutex_init"]), notes

    # Passing read-only to a non-const pointer still reports unchecked.
    readonly = struct("Actions", "words: [u64; 12]") + one("fn actions_init(a: Actions) -> i32")
    report = judge(tmp_path, c, readonly)
    assert report["S.actions_init"][0] == "unchecked", report


@pytest.mark.parametrize(
    "c, blood, entry",
    [
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_init(actions_t *a);",
            struct("Actions", "words: [u64; 8]") + one("fn actions_init(mut a: Actions) -> i32"),
            "S.actions_init",
        ),
        (
            "typedef struct { long words_c[10]; } actions_t; int actions_init(actions_t *a);",
            struct("Actions", "bytes: [u8; 96]") + one("fn actions_init(mut a: Actions) -> i32"),
            "S.actions_init",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_take(actions_t a);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_take(move a: Actions) -> i32"),
            "S.actions_take",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; "
            "int actions_init(actions_t *a); int actions_take(actions_t a);",
            struct("Actions", "words: [u64; 12]")
            + one("fn actions_init(mut a: Actions) -> i32\n    fn actions_take(move a: Actions) -> i32"),
            "S.actions_init",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; actions_t *actions_get(void);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_get() -> std.ffi.Ptr<Actions>"),
            "S.actions_get",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; "
            "int actions_init(actions_t *a); actions_t *actions_get(void);",
            struct("Actions", "words: [u64; 12]")
            + one("fn actions_init(mut a: Actions) -> i32\n    fn actions_get() -> std.ffi.Ptr<Actions>"),
            "S.actions_init",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; void actions_each(void (*cb)(actions_t *a));",
            struct("Actions", "words: [u64; 12]") + one("fn actions_each(cb: std.ffi.CFn<fn(mut Actions)>)"),
            "S.actions_each",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; "
            "void actions_each(const actions_t *a, void (*cb)(const actions_t *a));",
            struct("Actions", "words: [u64; 12]")
            + one("fn actions_each(a: Actions, cb: std.ffi.CFn<fn(std.ffi.Ptr<Actions>)>)"),
            "S.actions_each",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_out(actions_t **out);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_out(mut out: std.ffi.Ptr<Actions>) -> i32"),
            "S.actions_out",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_out(actions_t **out);",
            struct("Actions", "words: [u64; 12]")
            + one("fn actions_out(out: std.ffi.MutPtr<std.ffi.Ptr<Actions>>) -> i32"),
            "S.actions_out",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_many(actions_t *a, size_t n);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_many(mut a: [Actions]) -> i32"),
            "S.actions_many",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_many(actions_t *a);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_many(@ptr mut a: [Actions]) -> i32"),
            "S.actions_many",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_arr(actions_t (*a)[2]);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_arr(a: std.ffi.MutPtr<[Actions; 2]>) -> i32"),
            "S.actions_arr",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_arr(actions_t a[]);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_arr(mut a: Actions) -> i32"),
            "S.actions_arr",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; "
            "typedef struct { actions_t a; int x; } wrap_t; int wrap_init(wrap_t *w);",
            struct("Actions", "words: [u64; 12]")
            + struct("Wrap", "a: Actions, x: i32")
            + one("fn wrap_init(mut w: Wrap) -> i32"),
            "S.wrap_init",
        ),
        (
            "typedef struct { char data[80]; } buf_t; int buf_init(buf_t *b);",
            struct("Buf", "data: [u8; 96]") + one("fn buf_init(mut b: Buf) -> i32"),
            "S.buf_init",
        ),
        (
            "typedef struct { int a; } small_t; int small_init(small_t *s);",
            struct("Small", "x: u64, y: u64") + one("fn small_init(mut s: Small) -> i32"),
            "S.small_init",
        ),
    ],
    ids=[
        "smaller",
        "under-aligned",
        "by-value",
        "mixed-pointer-and-by-value",
        "returned-pointer",
        "mixed-input-and-returned-pointer",
        "callback-mut-struct",
        "callback-pointer",
        "out-param-mut-ptr",
        "out-param-double-ptr",
        "slice",
        "ptr-slice",
        "pointer-to-array",
        "incomplete-array-param",
        "embedded-in-repr-c-struct",
        "names-c-member",
        "scalar-fields",
    ],
)
def test_oversized_opaque_buffer_rejects_unsafe_cases(c, blood, entry, tmp_path):
    report = judge(tmp_path, c, blood)
    assert report[entry][0] == "incorrect", report


def test_option_str_return_and_bare_str_reason(tmp_path):
    (tmp_path / "x.h").write_text(
        "const char *get_const(const char *s);\n"
        "char *get_mut(void);\n"
        "int get_int(void);\n"
        "int *get_int_ptr(void);\n"
        "void *get_void_ptr(void);\n"
        "void take_str(const char *s);\n"
        "const char *bare_return(void);\n"
        "void with_cb(const char *(*cb)(void));\n"
    )
    bindings = (
        "extern service C {\n"
        "    fn get_const(s: std.ffi.CStr) -> Option<str>\n"
        "    fn get_mut() -> Option<str>\n"
        "    fn get_int() -> Option<str>\n"
        "    fn get_int_ptr() -> Option<str>\n"
        "    fn get_void_ptr() -> Option<str>\n"
        "    fn take_str(s: str)\n"
        "    fn bare_return() -> str\n"
        "    fn with_cb(cb: std.ffi.CFn<fn() -> Option<str>>)\n"
        "}\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert code == 1, out
    assert names(out["correct"]) == ["C.get_const", "C.get_mut"], out
    assert names(out["incorrect"]) == ["C.get_int", "C.get_int_ptr", "C.get_void_ptr"], out
    reasons = {e["function"]: e["why"] for e in out["unchecked"]}
    assert set(reasons) == {"C.take_str", "C.bare_return", "C.with_cb"}, out
    assert "std.ffi.CStr" in reasons["C.take_str"] and "[u8]" in reasons["C.take_str"], out
    assert "not declared" not in reasons["C.take_str"], out
    assert "std.ffi.CStr" in reasons["C.bare_return"] and "[u8]" in reasons["C.bare_return"], out


def test_non_decimal_array_lengths(tmp_path):
    (tmp_path / "x.h").write_text("struct Buf { unsigned char data[16]; };\n")
    for literal in ("0x10", "0X10", "0x1_0", "0o20", "0O20", "0b10000", "0B1_0000"):
        bindings = f"@repr(C)\nstruct Buf {{ data: [u8; {literal}] }}\n"
        code, out = check(tmp_path, bindings, tmp_path / "x.h", "--struct", "Buf=struct Buf")
        assert (code, names(out["correct"]), out["incorrect"], out["unchecked"]) == (0, ["Buf"], [], []), (literal, out)

    mismatch = "@repr(C)\nstruct Buf { data: [u8; 0x11] }\n"
    code, out = check(tmp_path, mismatch, tmp_path / "x.h", "--struct", "Buf=struct Buf")
    assert code == 1 and names(out["incorrect"]) == ["Buf"] and out["unchecked"] == [], out

    for bad in ("16usize", "0x10usize", "0x_", "0_x10", "0o8", "0b2"):
        bindings = f"@repr(C)\nstruct Buf {{ data: [u8; {bad}] }}\n"
        code, out = check(tmp_path, bindings, tmp_path / "x.h", "--struct", "Buf=struct Buf")
        assert code == 0 and out["correct"] == [] and out["incorrect"] == [], (bad, out)
        assert f"array length {bad}" in out["unchecked"][0]["why"], (bad, out)


def test_slice_length_mismatch_diagnostics(tmp_path):
    (tmp_path / "x.h").write_text(
        "#include <stddef.h>\n"
        "int run(const float *flat, size_t len, int ch, int n);\n"
        "int size_of(const char *s, size_t n, float *out);\n"
        "int fill(float *out, int n);\n"
        "int short_call(const float *flat, size_t len, int ch);\n"
    )
    bindings = (
        "extern service C {\n"
        "    fn run(@ptr flat: [f32], ch: i32, n: i32) -> i32\n"
        "    fn size_of(s: [u8], mut out: [f32]) -> i32\n"
        "    fn fill(mut out: [f32], n: i32) -> i32\n"
        "    fn short_call(@ptr flat: [f32], len: usize) -> i32\n"
        "}\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert code == 1 and not out["correct"] and not out["unchecked"], out
    diffs = {e["function"]: e["differences"] for e in out["incorrect"]}

    assert diffs["C.run"] == [
        "flat: @ptr omits the slice length, and C takes size_t after it; remove @ptr",
    ], diffs["C.run"]
    assert diffs["C.size_of"] == [
        "out: [f32] passes a pointer and a size_t, and C has no size_t after it; add @ptr",
    ], diffs["C.size_of"]
    assert diffs["C.fill"] == [
        "out: [f32] passes a pointer and a size_t, and C has no size_t after it; add @ptr",
    ], diffs["C.fill"]
    # Explicit usize length after @ptr is kept; only the missing trailing argument is reported.
    assert diffs["C.short_call"] == ["Blood passes 2 arguments, C takes 3"], diffs["C.short_call"]


def test_parenthesized_float_constants(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define POS (1.5)\n"
        "#define NEG (-1.5)\n"
        "#define POS_F (1.5f)\n"
        "#define NEG_F (-1.5f)\n"
        "#define SCI (-1.5e-2)\n"
        "#define HEX (-0x1.8p+1)\n"
    )
    bindings = (
        "const POS: f64 = (1.5)\n"
        "const NEG: f64 = -(1.5)\n"
        "const POS_F: f32 = +(1.5)\n"
        "const NEG_F: f32 = -((1.5f32))\n"
        "const SCI: f64 = -(1.5e-2)\n"
        "const HEX: f64 = -(0x1.8p+1)\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (code, [e["constant"] for e in out["correct"]], out["incorrect"], out["unchecked"]) == (
        0,
        ["POS", "NEG", "POS_F", "NEG_F", "SCI", "HEX"],
        [],
        [],
    ), out

    # Nested parens and double negation evaluate accurately; mismatches are caught.
    nested = (
        "const POS: f64 = ((1.5))\nconst POS_F: f32 = -(-1.5f32)\nconst NEG: f64 = (1.5)\nconst NEG_F: f32 = +(1.5)\n"
    )
    code, out = check(tmp_path, nested, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        out["unchecked"],
    ) == (
        1,
        ["POS", "POS_F"],
        ["NEG", "NEG_F"],
        [],
    ), out

    # Malformed or unbalanced parenthesized floats stay unchecked without crashing.
    for bad in ("(1.5", "(1.5))", "()"):
        code, out = check(tmp_path, f"const POS: f64 = {bad}\n", tmp_path / "x.h")
        assert (code, out["correct"], out["incorrect"], [e["constant"] for e in out["unchecked"]]) == (
            0,
            [],
            [],
            ["POS"],
        ), (bad, out)


def test_float_arithmetic_constants(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define HALF (1.0 / 2.0)\n"
        "#define SIX (2.0 * 3.0)\n"
        "#define SUM (1.0 + 2.5)\n"
        "#define PAREN ((1.5) + (1.5))\n"
        "#define NEG (1.0 + -2.0)\n"
        "#define PREC ((1.0 + 2.0) * 3.0)\n"
        "#define HEX_MUL (0x1p2 * 2.0)\n"
        "#define THIRD (1.0f / 3.0f)\n"
        "#define WRONG 2.0\n"
    )
    bindings = (
        "const HALF: f64 = 1.0 / 2.0\n"
        "const SIX: f64 = 2.0 * 3.0\n"
        "const SUM: f64 = 1.0 + 2.5\n"
        "const PAREN: f64 = (1.5) + (1.5)\n"
        "const NEG: f64 = 1.0 + -2.0\n"
        "const PREC: f64 = (1.0 + 2.0) * 3.0\n"
        "const HEX_MUL: f64 = 0x1p2 * 2.0\n"
        "const THIRD: f32 = 1.0f32 / 3.0f32\n"
        "const WRONG: f64 = 1.0 + 2.0\n"
        "const DIV_ZERO: f64 = 1.0 / 0.0\n"
    )
    (tmp_path / "z.h").write_text("#define DIV_ZERO 0.0\n")
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        ["HALF", "SIX", "SUM", "PAREN", "NEG", "PREC", "HEX_MUL", "THIRD"],
        ["WRONG"],
        [],
    ), out
    code, out = check(tmp_path, "const DIV_ZERO: f64 = 1.0 / 0.0\n", tmp_path / "z.h")
    assert (code, out["correct"], out["incorrect"], [e["constant"] for e in out["unchecked"]]) == (
        0,
        [],
        [],
        ["DIV_ZERO"],
    ), out


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("f64", "5.0 % 2.0", 1.0),
        ("f32", "5.5f32 % 2.0f32", 1.5),
        ("f64", "-5.5 % 2.0", -1.5),
        ("f64", "5.5 % -2.0", 1.5),
        ("f64", "(10.0 + 1.0) % 4.0", 3.0),
        ("f64", "10.0 - 5.0 % 2.0", 9.0),
        ("f64", "11.0 % 3.0 * 2.0", 4.0),
        ("f64", "5.0 % 0.0", None),
    ],
)
def test_float_remainder_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr}\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("f64", "(-1.5f64).abs()", 1.5),
        ("f64", "1.9f64.floor()", 1.0),
        ("f64", "1.1f64.ceil()", 2.0),
        ("f64", "(-1.9f64).ceil()", -1.0),
        ("f64", "-1.9f64.ceil()", -2.0),  # postfix binds tighter than unary minus
        ("f64", "-1.5f64.abs()", -1.5),  # postfix binds tighter than unary minus
        ("f64", "(-1.2f64).floor().abs()", 2.0),  # chaining
        ("f32", "(-1.5f32).abs()", 1.5),
        ("f64", "1.0 + 2.9f64.floor()", 3.0),
        ("f64", "(1.0 + 2.9f64).floor()", 3.0),
        ("f64", "1.5f64.abs(1)", None),  # wrong arity stays unchecked
        ("f64", "1.5f64.sin()", None),  # unsupported method stays unchecked
        ("f64", "1.5f64.abs", None),
        ("f64", "1.5f64.round()", 2.0),
        ("f64", "2.5f64.round()", 3.0),  # half away from zero (not banker's rounding)
        ("f64", "(-1.5f64).round()", -2.0),
        ("f64", "(-2.5f64).round()", -3.0),
        ("f64", "0.49999999999999994f64.round()", 0.0),
        ("f64", "1.9f64.trunc()", 1.0),
        ("f64", "(-1.9f64).trunc()", -1.0),
        ("f64", "4.0f64.sqrt()", 2.0),
        ("f64", "0.0f64.sqrt()", 0.0),
        ("f64", "-4.0f64.sqrt()", -2.0),  # postfix binds tighter than unary minus
        ("f64", "(-4.0f64).sqrt()", None),  # negative sqrt is NaN -> unchecked
        ("f32", "2.0f32.sqrt()", 1.4142135381698608),  # f32 narrowing
        ("f64", "(-2.5f64).round().abs().sqrt().trunc()", 1.0),  # chaining
        ("f64", "1.5f64.round(1)", None),  # wrong arity
        ("f64", "1.5f64.trunc(1)", None),
        ("f64", "4.0f64.sqrt(2)", None),
        ("f64", "4.0f64.sqrt", None),  # missing parentheses
    ],
)
def test_float_method_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr}\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("f64", "1.0f64.min(2.0f64)", 1.0),
        ("f64", "1.0f64.max(2.0f64)", 2.0),
        ("f64", "2.5f64.min(-3.5f64)", -3.5),
        ("f64", "(-2.5f64).max(-3.5f64)", -2.5),
        ("f64", "-1.0f64.max(2.0f64)", -2.0),  # postfix binds tighter than unary minus
        ("f64", "(-1.0f64).max(2.0f64)", 2.0),
        ("f64", "1.0f64.min(2.0f64 + 3.0f64).max(0.5f64)", 1.0),  # expression arg and chaining
        ("f64", "1.0f64.max(2.0f64.min(1.5f64))", 1.5),  # nested
        ("f32", "1.0f32.min(2.0f32)", 1.0),
        ("f32", "1.0f32.max(0.1f32)", 1.0),
        ("f32", "0.1f32.min(0.2f32)", 0.10000000149011612),
        ("f64", "1.0f64.min()", None),  # wrong arity
        ("f64", "1.0f64.max(2.0f64, 3.0f64)", None),  # wrong arity
        ("f64", "1.0f64.min(2.0f32)", None),  # mismatched suffixes
        ("f32", "1.0f32.max(1e39f32)", None),  # overflows f32 to inf
        ("f64", "1.0f64.min(1.0f64 / 0.0f64)", None),  # non-finite arg
    ],
)
def test_float_min_max_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr}\n"])
    assert constant.value == expected


def test_int_comparison_constants(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define SAME 1\n"
        "#define GREATER 1\n"
        "#define DIFF 0\n"
        "#define NEQ 1\n"
        "#define GE 1\n"
        "#define LE 1\n"
        "#define COMBO 1\n"
        "#define BAD 1\n"
    )
    bindings = (
        "const SAME: bool = 1i32 == 1i32\n"
        "const GREATER: bool = 2i32 > 1i32\n"
        "const DIFF: bool = 1i32 == 2i32\n"
        "const NEQ: bool = 1i32 != 2i32\n"
        "const GE: bool = 2u32 >= 2u32\n"
        "const LE: bool = 1u32 <= 2u32\n"
        "const COMBO: bool = 1i32 < 2i32 && 3i32 > 2i32\n"
        "const BAD: bool = 1i32 > 2i32\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        out["unchecked"],
    ) == (
        1,
        ["SAME", "GREATER", "DIFF", "NEQ", "GE", "LE", "COMBO"],
        ["BAD"],
        [],
    ), out


def test_bool_comparison_constants(tmp_path):
    (tmp_path / "x.h").write_text("#define SAME 1\n#define DIFF 1\n#define WRONG 0\n#define MIXED 1\n")
    bindings = (
        "const SAME: bool = true == true\n"
        "const DIFF: bool = true != false\n"
        "const WRONG: bool = SAME == DIFF\n"
        "const MIXED: bool = true == 1\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert code == 1, out
    assert [e["constant"] for e in out["correct"]] == ["SAME", "DIFF"]
    assert [e["constant"] for e in out["incorrect"]] == ["WRONG"]
    assert [e["constant"] for e in out["unchecked"]] == ["MIXED"]


def test_const_references_earlier_consts(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define READ (1 << 0)\n"
        "#define WRITE (1 << 1)\n"
        "#define RW (READ | WRITE)\n"
        "#define BASE 4\n"
        "#define TWICE (BASE * 2)\n"
        "#define FWD 2\n"
        "#define LATER 2\n"
        "#define CYC_A 1\n"
        "#define CYC_B 1\n"
    )
    bindings = (
        "const READ: u32 = 1 << 0\n"
        "const WRITE: u32 = 1 << 1\n"
        "const RW: u32 = READ | WRITE\n"
        "const BASE: i32 = 4\n"
        "const TWICE: i32 = BASE * 2\n"
        "const FWD: i32 = LATER\n"
        "const LATER: i32 = 2\n"
        "const CYC_A: i32 = CYC_B\n"
        "const CYC_B: i32 = CYC_A\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        out["incorrect"],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        0,
        ["READ", "WRITE", "RW", "BASE", "TWICE", "LATER"],
        [],
        ["FWD", "CYC_A", "CYC_B"],
    ), out


def test_check_float_exponent_underscores(tmp_path):
    """Decimal float constants with underscores in exponents are checked."""
    (tmp_path / "exp.h").write_text("#define BIG 1.0e10\n#define BIG_DEC 1000.0e10\n#define SMALL 1.0e-10\n")
    bindings = "const BIG: f64 = 1e+1_0\nconst BIG_DEC: f64 = 1_000.0e+1_0\nconst SMALL: f64 = 1e-1_0\n"
    code, out = check(tmp_path, bindings, tmp_path / "exp.h")
    assert (code, [e["constant"] for e in out["correct"]], out["incorrect"], out["unchecked"]) == (
        0,
        ["BIG", "BIG_DEC", "SMALL"],
        [],
        [],
    ), out


def test_int_const_methods(tmp_path):
    """Typed integer wrapping, saturating, and abs const methods are evaluated."""
    (tmp_path / "x.h").write_text(
        "#define WADD_U32 3u\n"
        "#define WADD_OVF 0u\n"
        "#define WSUB_U32 0xFFFFFFFFu\n"
        "#define WMUL_U32 6u\n"
        "#define WMUL_OVF 0u\n"
        "#define WADD_I32 (-2147483647 - 1)\n"
        "#define WSUB_I32 2147483647\n"
        "#define WMUL_I8 (-128)\n"
        "#define SADD_U32 0xFFFFFFFFu\n"
        "#define SSUB_U32 0u\n"
        "#define SADD_I32 2147483647\n"
        "#define SSUB_I32 (-2147483647 - 1)\n"
        "#define ABS_NEG 5\n"
        "#define ABS_POS 5\n"
        "#define ABS_ZERO 0\n"
        "#define ABS_PREC (-5)\n"
        "#define CHAINED 9u\n"
        "#define CAST_RECV 0xFFFFFFFFu\n"
        "#define WRONG 10u\n"
        "#define UNTYPED 3u\n"
        "#define UNTYPED_ABS 5\n"
        "#define MIN_ABS 0\n"
        "#define MIN_I8_ABS 0\n"
        "#define UNSIGNED_ABS 5u\n"
        "#define TYPE_MISMATCH 3u\n"
        "#define OUT_OF_RANGE_ARG 1u\n"
        "#define UNKNOWN_METHOD 3u\n"
        "#define BAD_ARITY 3u\n"
        "#define BAD_ABS_ARITY 5\n"
    )
    bindings = (
        "const WADD_U32: u32 = 1u32.wrapping_add(2u32)\n"
        "const WADD_OVF: u32 = 0xFFFFFFFFu32.wrapping_add(1u32)\n"
        "const WSUB_U32: u32 = 1u32.wrapping_sub(2u32)\n"
        "const WMUL_U32: u32 = 2u32.wrapping_mul(3u32)\n"
        "const WMUL_OVF: u32 = 0x10000u32.wrapping_mul(0x10000u32)\n"
        "const WADD_I32: i32 = 2147483647i32.wrapping_add(1i32)\n"
        "const WSUB_I32: i32 = (-2147483648i32).wrapping_sub(1i32)\n"
        "const WMUL_I8: i8 = (-128i8).wrapping_mul(-1i8)\n"
        "const SADD_U32: u32 = 0xFFFFFFFFu32.saturating_add(1u32)\n"
        "const SSUB_U32: u32 = 0u32.saturating_sub(1u32)\n"
        "const SADD_I32: i32 = 2147483647i32.saturating_add(10i32)\n"
        "const SSUB_I32: i32 = (-2147483648i32).saturating_sub(10i32)\n"
        "const ABS_NEG: i32 = (-5i32).abs()\n"
        "const ABS_POS: i32 = 5i32.abs()\n"
        "const ABS_ZERO: i32 = 0i32.abs()\n"
        "const ABS_PREC: i32 = -5i32.abs()\n"
        "const CHAINED: u32 = 1u32.wrapping_add(2u32).wrapping_mul(3u32)\n"
        "const CAST_RECV: u32 = (1 as u32).wrapping_sub(2u32)\n"
        "const WRONG: u32 = 1u32.wrapping_add(2u32)\n"
        "const UNTYPED: u32 = 1.wrapping_add(2)\n"
        "const UNTYPED_ABS: i32 = (-5).abs()\n"
        "const MIN_ABS: i32 = (-2147483648i32).abs()\n"
        "const MIN_I8_ABS: i8 = (-128i8).abs()\n"
        "const UNSIGNED_ABS: u32 = 5u32.abs()\n"
        "const TYPE_MISMATCH: u32 = 1u32.wrapping_add(2i32)\n"
        "const OUT_OF_RANGE_ARG: u8 = 1u8.wrapping_add(300)\n"
        "const UNKNOWN_METHOD: u32 = 1u32.unknown_method(2u32)\n"
        "const BAD_ARITY: u32 = 1u32.wrapping_add()\n"
        "const BAD_ABS_ARITY: i32 = (-5i32).abs(1i32)\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        [
            "WADD_U32",
            "WADD_OVF",
            "WSUB_U32",
            "WMUL_U32",
            "WMUL_OVF",
            "WADD_I32",
            "WSUB_I32",
            "WMUL_I8",
            "SADD_U32",
            "SSUB_U32",
            "SADD_I32",
            "SSUB_I32",
            "ABS_NEG",
            "ABS_POS",
            "ABS_ZERO",
            "ABS_PREC",
            "CHAINED",
            "CAST_RECV",
        ],
        ["WRONG"],
        [
            "UNTYPED",
            "UNTYPED_ABS",
            "MIN_ABS",
            "MIN_I8_ABS",
            "UNSIGNED_ABS",
            "TYPE_MISMATCH",
            "OUT_OF_RANGE_ARG",
            "UNKNOWN_METHOD",
            "BAD_ARITY",
            "BAD_ABS_ARITY",
        ],
    ), out


def test_saturating_mul_and_wrapping_neg_constants(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define SMUL_U8 255\n"
        "#define SMUL_U8_OK 30\n"
        "#define SMUL_I8_HI 127\n"
        "#define SMUL_I8_LO (-128)\n"
        "#define SMUL_I8_NEG_NEG 127\n"
        "#define WNEG_I8_MIN (-128)\n"
        "#define WNEG_I32 2\n"
        "#define WNEG_U8 255\n"
        "#define WNEG_U8_ZERO 0\n"
        "#define CHAINED 255\n"
        "#define WRONG 1\n"
        "#define UNTYPED_SMUL 10\n"
        "#define UNTYPED_WNEG (-5)\n"
        "#define TYPE_MISMATCH 10\n"
        "#define OUT_OF_RANGE_RECV 1\n"
        "#define OUT_OF_RANGE_ARG 1\n"
        "#define BAD_SMUL_ARITY 1\n"
        "#define BAD_WNEG_ARITY 1\n"
    )
    bindings = (
        "const SMUL_U8: u8 = 0x41u8.saturating_mul(10u8)\n"
        "const SMUL_U8_OK: u8 = 5u8.saturating_mul(6u8)\n"
        "const SMUL_I8_HI: i8 = 20i8.saturating_mul(10i8)\n"
        "const SMUL_I8_LO: i8 = (-20i8).saturating_mul(10i8)\n"
        "const SMUL_I8_NEG_NEG: i8 = (-128i8).saturating_mul(-1i8)\n"
        "const WNEG_I8_MIN: i8 = (-128i8).wrapping_neg()\n"
        "const WNEG_I32: i32 = (-2i32).wrapping_neg()\n"
        "const WNEG_U8: u8 = 1u8.wrapping_neg()\n"
        "const WNEG_U8_ZERO: u8 = 0u8.wrapping_neg()\n"
        "const CHAINED: u8 = 1u8.wrapping_neg().saturating_mul(2u8)\n"
        "const WRONG: u8 = 0x41u8.saturating_mul(10u8)\n"
        "const UNTYPED_SMUL: u8 = 5.saturating_mul(2)\n"
        "const UNTYPED_WNEG: i32 = 5.wrapping_neg()\n"
        "const TYPE_MISMATCH: u8 = 5u8.saturating_mul(2i8)\n"
        "const OUT_OF_RANGE_RECV: u8 = 300u8.wrapping_neg()\n"
        "const OUT_OF_RANGE_ARG: u8 = 1u8.saturating_mul(300)\n"
        "const BAD_SMUL_ARITY: u8 = 1u8.saturating_mul()\n"
        "const BAD_WNEG_ARITY: i32 = 1i32.wrapping_neg(1i32)\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        [
            "SMUL_U8",
            "SMUL_U8_OK",
            "SMUL_I8_HI",
            "SMUL_I8_LO",
            "SMUL_I8_NEG_NEG",
            "WNEG_I8_MIN",
            "WNEG_I32",
            "WNEG_U8",
            "WNEG_U8_ZERO",
            "CHAINED",
        ],
        ["WRONG"],
        [
            "UNTYPED_SMUL",
            "UNTYPED_WNEG",
            "TYPE_MISMATCH",
            "OUT_OF_RANGE_RECV",
            "OUT_OF_RANGE_ARG",
            "BAD_SMUL_ARITY",
            "BAD_WNEG_ARITY",
        ],
    ), out


def test_float_comparison_constants(tmp_path):
    """Typed floating-point comparison const expressions are evaluated."""
    (tmp_path / "x.h").write_text(
        "#define LT_F32 1\n"
        "#define LE_F32 1\n"
        "#define GT_F32 0\n"
        "#define GE_F32 1\n"
        "#define EQ_F32 1\n"
        "#define NE_F32 1\n"
        "#define LT_F64 1\n"
        "#define LE_F64 1\n"
        "#define GT_F64 1\n"
        "#define GE_F64 1\n"
        "#define EQ_F64 1\n"
        "#define NE_F64 1\n"
        "#define ARITH_CMP 1\n"
        "#define REM_CMP 1\n"
        "#define EXP_CMP 1\n"
        "#define HEX_CMP 1\n"
        "#define COMBO_AND 1\n"
        "#define COMBO_OR 1\n"
        "#define COMBO_NOT 1\n"
        "#define BASE_F64 1.5\n"
        "#define REF_CMP 1\n"
        "#define WRONG 1\n"
        "#define UNTYPED_LT 1\n"
        "#define UNTYPED_EQ 1\n"
        "#define HALF_TYPED 1\n"
        "#define MISMATCH 1\n"
        "#define MIXED_INT 1\n"
    )
    bindings = (
        "const LT_F32: bool = 1.0f32 < 2.0f32\n"
        "const LE_F32: bool = 1.0f32 <= 1.0f32\n"
        "const GT_F32: bool = 1.0f32 > 2.0f32\n"
        "const GE_F32: bool = 2.0f32 >= 2.0f32\n"
        "const EQ_F32: bool = 1.5f32 == 1.5f32\n"
        "const NE_F32: bool = 1.0f32 != 2.0f32\n"
        "const LT_F64: bool = -2.0f64 < -1.0f64\n"
        "const LE_F64: bool = 2.0f64 <= 2.0f64\n"
        "const GT_F64: bool = 2.0f64 > 1.0f64\n"
        "const GE_F64: bool = 2.0f64 >= 2.0f64\n"
        "const EQ_F64: bool = 1.0f64 == 1.0f64\n"
        "const NE_F64: bool = 1.0f64 != 2.0f64\n"
        "const ARITH_CMP: bool = (1.0f64 + 2.0f64) == 3.0f64\n"
        "const REM_CMP: bool = (5.0f64 % 2.0f64) == 1.0f64\n"
        "const EXP_CMP: bool = 1.0e-2f64 < 1.0e+1f64\n"
        "const HEX_CMP: bool = 0x1.8p0f64 == 1.5f64\n"
        "const COMBO_AND: bool = 1.0f64 < 2.0f64 && 2.0f32 > 1.0f32\n"
        "const COMBO_OR: bool = 2.0f64 < 1.0f64 || 1.0f32 == 1.0f32\n"
        "const COMBO_NOT: bool = !(2.0f64 < 1.0f64)\n"
        "const BASE_F64: f64 = 1.5\n"
        "const REF_CMP: bool = BASE_F64 < 2.0f64\n"
        "const WRONG: bool = 2.0f64 < 1.0f64\n"
        "const UNTYPED_LT: bool = 1.0 < 2.0\n"
        "const UNTYPED_EQ: bool = 1.0 == 1.0\n"
        "const HALF_TYPED: bool = 1.0f64 < 2.0\n"
        "const MISMATCH: bool = 1.0f32 == 1.0f64\n"
        "const MIXED_INT: bool = 1.0f64 == 1i32\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        [
            "LT_F32",
            "LE_F32",
            "GT_F32",
            "GE_F32",
            "EQ_F32",
            "NE_F32",
            "LT_F64",
            "LE_F64",
            "GT_F64",
            "GE_F64",
            "EQ_F64",
            "NE_F64",
            "ARITH_CMP",
            "REM_CMP",
            "EXP_CMP",
            "HEX_CMP",
            "COMBO_AND",
            "COMBO_OR",
            "COMBO_NOT",
            "BASE_F64",
            "REF_CMP",
        ],
        ["WRONG"],
        ["UNTYPED_LT", "UNTYPED_EQ", "HALF_TYPED", "MISMATCH", "MIXED_INT"],
    ), out


def test_check_leading_and_trailing_zeros_constants(tmp_path):
    """Typed .leading_zeros() and .trailing_zeros() const methods are checked; untyped receivers stay unchecked."""
    (tmp_path / "bits.h").write_text(
        "#define LZ_U8 7\n"
        "#define TZ_U8 3\n"
        "#define LZ_U32 31\n"
        "#define TZ_U32 3\n"
        "#define LZ_U64 63\n"
        "#define TZ_U64 4\n"
        "#define LZ_I32 31\n"
        "#define TZ_I32 3\n"
        "#define LZ_NEG_I32 0\n"
        "#define TZ_NEG_I32 3\n"
        "#define LZ_ZERO_U32 32\n"
        "#define TZ_ZERO_U32 32\n"
        "#define LZ_ZERO_U8 8\n"
        "#define TZ_ZERO_U64 64\n"
        "#define LZ_CAST 31\n"
        "#define TZ_SHIFT 3\n"
        "#define CHAINED 0\n"
        "#define BAD 30\n"
        "#define UNTYPED_LZ 31\n"
        "#define UNTYPED_TZ 32\n"
        "#define UNSUPPORTED 1\n"
        "#define EXTRA_ARG 31\n"
    )
    bindings = (
        "const LZ_U8: u32 = 0x01u8.leading_zeros()\n"
        "const TZ_U8: u32 = 0x08u8.trailing_zeros()\n"
        "const LZ_U32: u32 = 0x01u32.leading_zeros()\n"
        "const TZ_U32: u32 = 0x08u32.trailing_zeros()\n"
        "const LZ_U64: u32 = 0x01u64.leading_zeros()\n"
        "const TZ_U64: u32 = 0x10u64.trailing_zeros()\n"
        "const LZ_I32: u32 = 0x01i32.leading_zeros()\n"
        "const TZ_I32: u32 = 0x08i32.trailing_zeros()\n"
        "const LZ_NEG_I32: u32 = (-1i32).leading_zeros()\n"
        "const TZ_NEG_I32: u32 = (-8i32).trailing_zeros()\n"
        "const LZ_ZERO_U32: u32 = 0u32.leading_zeros()\n"
        "const TZ_ZERO_U32: u32 = 0u32.trailing_zeros()\n"
        "const LZ_ZERO_U8: u32 = 0u8.leading_zeros()\n"
        "const TZ_ZERO_U64: u32 = 0u64.trailing_zeros()\n"
        "const LZ_CAST: u32 = (0x01 as u32).leading_zeros()\n"
        "const TZ_SHIFT: u32 = (1u8 << 3).trailing_zeros()\n"
        "const CHAINED: u32 = 0x01u8.leading_zeros().trailing_zeros()\n"
        "const BAD: u32 = 0x01u32.leading_zeros()\n"
        "const UNTYPED_LZ: u32 = 0x01.leading_zeros()\n"
        "const UNTYPED_TZ: u32 = 0.trailing_zeros()\n"
        "const UNSUPPORTED: u32 = 0x01u32.count_ones()\n"
        "const EXTRA_ARG: u32 = 0x01u32.leading_zeros(1)\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "bits.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        [
            "LZ_U8",
            "TZ_U8",
            "LZ_U32",
            "TZ_U32",
            "LZ_U64",
            "TZ_U64",
            "LZ_I32",
            "TZ_I32",
            "LZ_NEG_I32",
            "TZ_NEG_I32",
            "LZ_ZERO_U32",
            "TZ_ZERO_U32",
            "LZ_ZERO_U8",
            "TZ_ZERO_U64",
            "LZ_CAST",
            "TZ_SHIFT",
            "CHAINED",
        ],
        ["BAD"],
        ["UNTYPED_LZ", "UNTYPED_TZ", "UNSUPPORTED", "EXTRA_ARG"],
    ), out


def test_check_integer_bit_methods(tmp_path):
    header = tmp_path / "bits.h"
    header.write_text(
        "#define SWAPPED 0x04030201\n#define REVERSED 240\n#define LEFT 3\n#define RIGHT 192\n"
        "#define SIGNED -128\n#define CHAIN 192\n#define WRONG 0\n#define UNKNOWN 1\n"
    )
    bindings = (
        "const SWAPPED: u32 = 0x01020304u32.swap_bytes()\n"
        "const REVERSED: u8 = 0x0fu8.reverse_bits()\n"
        "const LEFT: u8 = 0x81u8.rotate_left(1)\n"
        "const RIGHT: u8 = 0x81u8.rotate_right(9)\n"
        "const SIGNED: i8 = 1i8.rotate_right(1)\n"
        "const CHAIN: u8 = 0x81u8.rotate_left(1).reverse_bits()\n"
        "const WRONG: u16 = 1u16.swap_bytes()\n"
        "const UNKNOWN: u32 = 1.reverse_bits()\n"
    )
    code, out = check(tmp_path, bindings, header)
    assert code == 1
    assert [e["constant"] for e in out["correct"]] == ["SWAPPED", "REVERSED", "LEFT", "RIGHT", "SIGNED", "CHAIN"]
    assert [e["constant"] for e in out["incorrect"]] == ["WRONG"]
    assert [e["constant"] for e in out["unchecked"]] == ["UNKNOWN"]


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("u8", "0xf0u8.swap_bytes()", 240),
        ("i16", "(-256i16).swap_bytes()", 255),
        ("u64", "1u64.swap_bytes()", 1 << 56),
        ("usize", "1usize.swap_bytes().swap_bytes()", 1),
        ("isize", "(-2isize).reverse_bits().reverse_bits()", -2),
        ("i8", "1i8.reverse_bits()", -128),
        ("i8", "(-128i8).rotate_left(9)", 1),
        ("u16", "0x1234u16.rotate_right(16)", 0x1234),
        ("u8", "1u8.rotate_left(0)", 1),
        ("u8", "1u8.rotate_left(8 + 1u8)", 2),
        ("u32", "1u8.reverse_bits().leading_zeros()", 0),
        ("u8", "1.swap_bytes()", None),
        ("u8", "1.rotate_left(1)", None),
        ("u8", "1u8.reverse_bits(2)", None),
        ("u8", "1u8.swap_bytes(1)", None),
        ("u8", "1u8.rotate_right()", None),
        ("i8", "1i8.rotate_left(-1)", None),
        ("u8", "1u8.rotate_right(256)", None),
        ("u8", "1u8.rotate_left(1u32)", None),
        ("u8", "1u8.rotate_left(1u8 + 1u16)", None),
        ("u8", "256u8.rotate_left(1)", None),
        ("i8", "(-129i8).reverse_bits()", None),
    ],
)
def test_integer_bit_method_values(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr}\n"])
    assert constant.value == expected


def test_check_const_if_else_expressions(tmp_path):
    """Top-level constant if/else expressions are evaluated; missing else or unsupported conditions stay unchecked."""
    (tmp_path / "cond.h").write_text(
        "#define FLAG_T 1\n"
        "#define FLAG_F 2\n"
        "#define CMP_T 10\n"
        "#define CMP_F 20\n"
        "#define LOGIC 7\n"
        "#define FLOAT_CMP 3\n"
        "#define NESTED 42\n"
        "#define ELSE_IF 30\n"
        "#define EXPR_BRANCH 12\n"
        "#define FLOAT_BRANCH 1.5\n"
        "#define BOOL_BRANCH 1\n"
        "#define REF_FLAG 1\n"
        "#define REF_IF 99\n"
        "#define WRONG 999\n"
        "#define NO_ELSE 1\n"
        "#define BAD_COND 1\n"
        "#define BAD_BRANCH 1\n"
        "#define TRAILING 3\n"
        "#define ELSE_IF_NO_ELSE 1\n"
    )
    bindings = (
        "const FLAG_T: i32 = if true { 1 } else { 2 }\n"
        "const FLAG_F: i32 = if false { 1 } else { 2 }\n"
        "const CMP_T: i32 = if 1i32 < 2i32 { 10 } else { 20 }\n"
        "const CMP_F: i32 = if 2i32 < 1i32 { 10 } else { 20 }\n"
        "const LOGIC: i32 = if !false && (1i32 == 1i32) { 7 } else { 8 }\n"
        "const FLOAT_CMP: i32 = if 1.0f64 < 2.0f64 { 3 } else { 4 }\n"
        "const NESTED: i32 = if true { if false { 1 } else { 42 } } else { 0 }\n"
        "const ELSE_IF: i32 = if false { 10 } else if true { 30 } else { 40 }\n"
        "const EXPR_BRANCH: i32 = if true { 4 * 3 } else { 0 }\n"
        "const FLOAT_BRANCH: f64 = if true { 1.5 } else { 2.5 }\n"
        "const BOOL_BRANCH: bool = if 1i32 < 2i32 { true } else { false }\n"
        "const REF_FLAG: bool = true\n"
        "const REF_IF: i32 = if REF_FLAG { 99 } else { 0 }\n"
        "const WRONG: i32 = if true { 1 } else { 2 }\n"
        "const NO_ELSE: i32 = if true { 1 }\n"
        "const BAD_COND: i32 = if unknown_flag() { 1 } else { 2 }\n"
        "const BAD_BRANCH: i32 = if true { unknown_val() } else { 2 }\n"
        "const TRAILING: i32 = if true { 1 } else { 2 } + 2\n"
        "const ELSE_IF_NO_ELSE: i32 = if true { 1 } else if false { 2 }\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "cond.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        [
            "FLAG_T",
            "FLAG_F",
            "CMP_T",
            "CMP_F",
            "LOGIC",
            "FLOAT_CMP",
            "NESTED",
            "ELSE_IF",
            "EXPR_BRANCH",
            "FLOAT_BRANCH",
            "BOOL_BRANCH",
            "REF_FLAG",
            "REF_IF",
        ],
        ["WRONG"],
        ["NO_ELSE", "BAD_COND", "BAD_BRANCH", "TRAILING", "ELSE_IF_NO_ELSE"],
    ), out


def test_multiline_const_expressions(tmp_path):
    """Multi-line const expressions with leading/trailing operators or parens are checked."""
    (tmp_path / "ml.h").write_text("#define A 3\n#define B 3\n#define C 3\n#define D 3\n#define BAD 9\n")
    bindings = (
        "const A: i32 = 1\n"
        "    | 2\n"
        "const B: i32 = (\n"
        "    1 | 2\n"
        ")\n"
        "const C: i32 = 1 |\n"
        "    2\n"
        "const D: i32 = (1\n"
        "    | 2)\n"
        "const BAD: i32 = 1\n"
        "    | 2\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "ml.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        out["unchecked"],
    ) == (1, ["A", "B", "C", "D"], ["BAD"], []), out


def test_c_static_const_scalar_constants(tmp_path):
    """C static const scalar declarations are compared against Blood const declarations."""
    (tmp_path / "sc.h").write_text(
        "static const int MY_LIMIT = 100;\n"
        "static const int MY_BAD = 42;\n"
        "static const double MY_RATIO = 1.5;\n"
        "#define MY_OTHER 100\n"
    )
    bindings = (
        "const MY_LIMIT: i32 = 100\nconst MY_BAD: i32 = 41\nconst MY_RATIO: f64 = 1.5\nconst MY_OTHER: i32 = 100\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "sc.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        out["unchecked"],
    ) == (1, ["MY_LIMIT", "MY_RATIO", "MY_OTHER"], ["MY_BAD"], []), out


def test_byte_string_array_constants(tmp_path):
    """Byte-string array constants like b\"hi\" are compared against C string macros."""
    (tmp_path / "bs.h").write_text('#define TAG "hi"\n#define ESC "a\\nb\\x41"\n#define BAD "yo"\n#define UNSUP "x"\n')
    bindings = (
        'const TAG: [u8; 2] = b"hi"\n'
        'const ESC: [u8; 4] = b"a\\nb\\x41"\n'
        'const BAD: [u8; 2] = b"hi"\n'
        'const UNSUP: [u8; 1] = b"\\u{41}"\n'
    )
    code, out = check(tmp_path, bindings, tmp_path / "bs.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (1, ["TAG", "ESC"], ["BAD"], ["UNSUP"]), out


def test_numeric_to_conversions_in_constants(tmp_path):
    """Blood .to_<int>() and .to_<float>() const conversions are evaluated."""
    (tmp_path / "conv.h").write_text(
        "#define ALL 0xFFFFFFFFU\n"
        "#define LIMIT 10ULL\n"
        "#define TWO 2.0\n"
        "#define HALF_F32 1.5f\n"
        "#define BAD_INT 7\n"
        "#define BAD_ARG 1\n"
    )
    bindings = (
        "const ALL: u32 = (-1i32).to_u32()\n"
        "const LIMIT: u64 = 10u32.to_u64()\n"
        "const TWO: f64 = 2i32.to_f64()\n"
        "const HALF_F32: f32 = 1.5f64.to_f32()\n"
        "const BAD_INT: u32 = 8i32.to_u32()\n"
        "const BAD_ARG: u32 = 1i32.to_u32(2)\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "conv.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (1, ["ALL", "LIMIT", "TWO", "HALF_F32"], ["BAD_INT"], ["BAD_ARG"]), out


def test_check_unsigned_popcount(tmp_path):
    """Unsigned typed .popcount() const methods are evaluated and keep the receiver type."""
    (tmp_path / "pop.h").write_text(
        "#define P_U8 4\n"
        "#define P_U8_ZERO 0\n"
        "#define P_U8_ALL 8\n"
        "#define P_U16 8\n"
        "#define P_U32 8\n"
        "#define P_U64 16\n"
        "#define P_U64_ALL 64\n"
        "#define P_USIZE 3\n"
        "#define P_CHAIN 1\n"
        "#define P_BAD 9\n"
        "#define P_SIGNED 3\n"
        "#define P_UNTYPED 4\n"
        "#define P_EXTRA_ARG 4\n"
        "#define P_WRONG_TY 4\n"
    )
    bindings = (
        "const P_U8: u8 = 0x0Fu8.popcount();\n"
        "const P_U8_ZERO: u8 = 0u8.popcount();\n"
        "const P_U8_ALL: u8 = 0xFFu8.popcount();\n"
        "const P_U16: u16 = 0x00FFu16.popcount();\n"
        "const P_U32: u32 = 0xF0F0u32.popcount();\n"
        "const P_U64: u64 = 0xFFFF_0000u64.popcount();\n"
        "const P_U64_ALL: u64 = 0xFFFF_FFFF_FFFF_FFFFu64.popcount();\n"
        "const P_USIZE: usize = 0b1011usize.popcount();\n"
        "const P_CHAIN: u8 = 0x0Fu8.popcount().popcount();\n"
        "const P_BAD: u32 = 0xF0F0u32.popcount();\n"
        "const P_SIGNED: i32 = 7i32.popcount();\n"
        "const P_UNTYPED: u32 = 0x0F.popcount();\n"
        "const P_EXTRA_ARG: u8 = 0x0Fu8.popcount(1);\n"
        "const P_WRONG_TY: u32 = 0x0Fu8.popcount();\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "pop.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        ["P_U8", "P_U8_ZERO", "P_U8_ALL", "P_U16", "P_U32", "P_U64", "P_U64_ALL", "P_USIZE", "P_CHAIN"],
        ["P_BAD"],
        ["P_SIGNED", "P_UNTYPED", "P_EXTRA_ARG", "P_WRONG_TY"],
    ), out


def test_check_float_to_bits(tmp_path):
    """Typed floating-point .to_bits() const methods evaluate to u32/u64 bit patterns."""
    (tmp_path / "bits.h").write_text(
        "#define TB64 0x3FF0000000000000ULL\n"
        "#define TB32 0x3F800000U\n"
        "#define NEG_ZERO32 0x80000000U\n"
        "#define NEG_ZERO64 0x8000000000000000ULL\n"
        "#define SUM32 0x3FC00000U\n"
        "#define BAD32 0x40000000U\n"
        "#define UNTYPED 0x3F800000U\n"
        "#define EXTRA_ARG 0x3F800000U\n"
        "#define WRONG_TY 0x3F800000ULL\n"
    )
    bindings = (
        "const TB64: u64 = 1.0f64.to_bits();\n"
        "const TB32: u32 = 1.0f32.to_bits();\n"
        "const NEG_ZERO32: u32 = (-0.0f32).to_bits();\n"
        "const NEG_ZERO64: u64 = (-0.0f64).to_bits();\n"
        "const SUM32: u32 = (1.0f32 + 0.5f32).to_bits();\n"
        "const BAD32: u32 = 1.0f32.to_bits();\n"
        "const UNTYPED: u32 = 1.0.to_bits();\n"
        "const EXTRA_ARG: u32 = 1.0f32.to_bits(1);\n"
        "const WRONG_TY: u64 = 1.0f32.to_bits();\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "bits.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        ["TB64", "TB32", "NEG_ZERO32", "NEG_ZERO64", "SUM32"],
        ["BAD32"],
        ["UNTYPED", "EXTRA_ARG", "WRONG_TY"],
    ), out


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("f64", "27.0f64.cbrt()", 3.0),
        ("f64", "(-8.0f64).cbrt()", -2.0),
        ("f32", "(-27.0f32).cbrt()", -3.0),
        ("f64", "0.0f64.cbrt()", 0.0),
        ("f64", "3.0f64.hypot(4.0f64)", 5.0),
        ("f32", "3.0f32.hypot(4.0f32)", 5.0),
        ("f64", "(-8.0f64).cbrt().abs().hypot(0.0f64)", 2.0),
        ("f64", "(3.0f64.hypot(4.0f64) + 3.0f64).cbrt()", 2.0),
        ("f64", "27.0f64.cbrt(1.0f64)", None),
        ("f64", "3.0f64.hypot()", None),
        ("f64", "3.0f64.hypot(4.0f64, 5.0f64)", None),
        ("f64", "3.0f64.hypot(4.0f32)", None),
        ("f32", "3.4e38f32.hypot(3.4e38f32)", None),
        ("f64", "1.5e308f64.hypot(1.5e308f64)", None),
    ],
)
def test_float_cbrt_and_hypot_values(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


def test_check_float_cbrt_and_hypot(tmp_path):
    (tmp_path / "m.h").write_text("#define CBRT_27 3.0\n#define HYP 5.0\n#define BAD 4.0\n#define OVER 1.0\n")
    bindings = (
        "const CBRT_27: f64 = 27.0f64.cbrt();\n"
        "const HYP: f64 = 3.0f64.hypot(4.0f64);\n"
        "const BAD: f64 = 3.0f64.hypot(4.0f64);\n"
        "const OVER: f32 = 3.4e38f32.hypot(3.4e38f32);\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "m.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (1, ["CBRT_27", "HYP"], ["BAD"], ["OVER"]), out


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("f64", "0.0f64.exp()", 1.0),
        ("f32", "0.0f32.exp()", 1.0),
        ("f64", "3.0f64.exp2()", 8.0),
        ("f32", "4.0f32.exp2()", 16.0),
        ("f64", "1.0f64.ln()", 0.0),
        ("f32", "1.0f32.ln()", 0.0),
        ("f64", "8.0f64.log2()", 3.0),
        ("f32", "16.0f32.log2()", 4.0),
        ("f64", "100.0f64.log10()", 2.0),
        ("f32", "1000.0f32.log10()", 3.0),
        ("f64", "3.0f64.exp2().log2()", 3.0),
        ("f64", "0.0f64.exp().ln()", 0.0),
        ("f64", "0.0f64.ln()", None),
        ("f64", "(-1.0f64).ln()", None),
        ("f64", "(-1.0f64).log2()", None),
        ("f64", "0.0f64.log10()", None),
        ("f64", "1000.0f64.exp()", None),
        ("f32", "100.0f32.exp()", None),
        ("f64", "2000.0f64.exp2()", None),
        ("f32", "130.0f32.exp2()", None),
        ("f64", "0.0f64.exp(1.0f64)", None),
        ("f64", "8.0f64.log2(2.0f64)", None),
    ],
)
def test_float_exp_and_log_values(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


def test_check_float_exp_and_log(tmp_path):
    (tmp_path / "exp.h").write_text(
        "#define EXP0 1.0\n"
        "#define EXP2_3 8.0\n"
        "#define LN1 0.0\n"
        "#define LOG2_8 3.0\n"
        "#define LOG10_100 2.0\n"
        "#define BAD 9.0\n"
        "#define DOMAIN 0.0\n"
        "#define OVER 1.0\n"
    )
    bindings = (
        "const EXP0: f64 = 0.0f64.exp();\n"
        "const EXP2_3: f64 = 3.0f64.exp2();\n"
        "const LN1: f64 = 1.0f64.ln();\n"
        "const LOG2_8: f64 = 8.0f64.log2();\n"
        "const LOG10_100: f64 = 100.0f64.log10();\n"
        "const BAD: f64 = 3.0f64.exp2();\n"
        "const DOMAIN: f64 = 0.0f64.ln();\n"
        "const OVER: f64 = 1000.0f64.exp();\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "exp.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (1, ["EXP0", "EXP2_3", "LN1", "LOG2_8", "LOG10_100"], ["BAD"], ["DOMAIN", "OVER"]), out


def test_check_float_predicates(tmp_path):
    """Floating-point .is_finite(), .is_infinite(), and .is_nan() const predicates evaluate cleanly."""
    (tmp_path / "pred.h").write_text(
        "#define FIN 1\n"
        "#define FIN32 1\n"
        "#define INF 1\n"
        "#define NEG_INF 1\n"
        "#define INF32 1\n"
        "#define NAN_CHECK 1\n"
        "#define NAN32 1\n"
        "#define FIN_INF 0\n"
        "#define NOT_FIN 1\n"
        "#define COMPOUND 1\n"
        "#define BAD 0\n"
        "#define EXTRA_ARG 1\n"
        "#define MISMATCH 1\n"
        "#define UNSUP 1\n"
    )
    bindings = (
        "const FIN: bool = 1.0f64.is_finite();\n"
        "const FIN32: bool = 1.0f32.is_finite();\n"
        "const INF: bool = (1.0f64 / 0.0f64).is_infinite();\n"
        "const NEG_INF: bool = (-1.0f64 / 0.0f64).is_infinite();\n"
        "const INF32: bool = (3.4e38f32 * 2.0f32).is_infinite();\n"
        "const NAN_CHECK: bool = (0.0f64 / 0.0f64).is_nan();\n"
        "const NAN32: bool = (0.0f32 / 0.0f32).is_nan();\n"
        "const FIN_INF: bool = (1.0f64 / 0.0f64).is_finite();\n"
        "const NOT_FIN: bool = !(1.0f64 / 0.0f64).is_finite();\n"
        "const COMPOUND: bool = 1.0f64.is_finite() && !(0.0f64 / 0.0f64).is_finite();\n"
        "const BAD: bool = 1.0f64.is_finite();\n"
        "const EXTRA_ARG: bool = 1.0f64.is_finite(1);\n"
        "const MISMATCH: bool = (1.0f64 + 1.0f32).is_finite();\n"
        "const UNSUP: bool = 1.0f64.is_normal();\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "pred.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        ["FIN", "FIN32", "INF", "NEG_INF", "INF32", "NAN_CHECK", "NAN32", "FIN_INF", "NOT_FIN", "COMPOUND"],
        ["BAD"],
        ["EXTRA_ARG", "MISMATCH", "UNSUP"],
    ), out
