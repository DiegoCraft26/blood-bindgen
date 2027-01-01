"""Constant expressions: each value here is the one that Blood gives, and the last tests ask Blood for them."""

import struct
import subprocess
import time

import pytest
from test_cli import needs_blood

from blood_bindgen import source
from blood_bindgen.check import check

PRELUDE = """
pub struct Point { x: i32, width: f32 }

pub enum Shape { Dot, Line }

const MASK: u8 = 0xF0
const LOW: i32 = -5
const ROW: [u16; 3] = [7, 8, 9]
const AT: Point = Point { width: 0.1, x: LOW }
const KIND: Shape = Shape.Line
"""
VALUES = [
    # The type of a literal is that of its place.
    ("u32", "~0 / 2", 0x7FFFFFFF),
    ("f32", "1e8 + 1.0 - 1e8", 0.0),
    ("u8", "~0xF0", 15),
    ("u8", "'z' - 'a'", 25),
    ("u32", "(~MASK).to_u32()", 15),
    ("u32", "{ let m: u8 = 0xF0; (~m).to_u32() }", 15),
    ("i32", "{ let a = 1u8; let b = a + 1; b.to_i32() }", 2),
    ("u64", "(~{ 1.5f32.to_bits() }).to_u64()", 0xC03FFFFF),
    ("i32", "match LOW { -5 => 1, _ => 2 }", 1),
    ("i32", "match 5i32 { n => n + 1i32 }", 6),
    ("i32", "match LOW { n => n }", -5),
    ("i32", "match LOW { 1 => 10, n => n + 1 }", -4),
    ("i32", "match LOW { -5 => 10, n => n + 1 }", 10),
    ("i32", "match KIND { Shape.Dot => 1, Shape.Line => 2 }", 2),
    ("i32", "match (1i32, 2i32) { (1i32, b) => b, _ => 0i32 }", 2),
    ("i32", "loop { break 7i32; }", 7),
    ("i32", "AT.x + ROW[1].to_i32()", 3),
    ("i32", "{ let (a, b) = (1i32, 2i32); a + b }", 3),
    ("i32", "(1i32, (2i32, 3i32)).1.0", 2),
    ("i32", "[[1i32, 2i32], [3i32, 4i32]][1][0]", 3),
    ("bool", "ROW == ROW", True),
    ("bool", "ROW != ROW", False),
    ("bool", "[7u16; 3] == [7u16, 7u16, 7u16]", True),
    ("bool", "ROW == [7u16, 8u16, 10u16]", False),
    ("bool", "ROW != [7u16, 8u16, 10u16]", True),
    ("bool", "(1i32, 2i32) == (1i32, 2i32)", True),
    ("bool", "(1i32, 2i32) == (1i32, 3i32)", False),
    ("bool", "(1i32, 2i32) != (1i32, 3i32)", True),
    ("bool", "[[1i32, 2i32], [3i32, 4i32]] == [[1i32, 2i32], [3i32, 5i32]]", False),
    ("bool", "[[1i32, 2i32], [3i32, 4i32]] != [[1i32, 2i32], [3i32, 5i32]]", True),
    ("bool", "(1i32, (2i32, 3i32)) == (1i32, (2i32, 4i32))", False),
    ("bool", "(1i32, (2i32, 3i32)) != (1i32, (2i32, 4i32))", True),
    # The width of an integer.
    ("u32", "(200u8 << 1).to_u32()", 144),
    ("i32", "1 << 31", -(2**31)),
    ("u8", "(0xFFu8 << 4u8) >> 4u8", 15),
    ("u32", "(~0x107u16.to_u8()).to_u32()", 248),
    ("bool", "1u8 < 256u32", True),
    ("bool", "1u32 << 3u32 == 8u32", True),
    # Floats are rounded once, and to the type that they have at each step.
    ("f64", "1.0f32.to_f64() / 3.0", 1 / 3),
    ("f32", "9007199791611905i64.to_f32()", 9007200328482816.0),
    ("f64", "2.5f64.floor()", 2.0),
    ("f64", "(-2.5f64).floor()", -3.0),
    ("bool", "0.1f32 + 0.2f32 == 0.3f32", True),
    ("u32", "-1.0f32.to_bits() & 0xFFFFFFFFu32", 0xBF800000),
    ("u32", "7u32 - 1.0f32.to_bits() % 5u32", 6),
    # `|` goes on with the line before, and so does a minus with a space after it.
    ("i32", "1\n    | 2", 3),
    ("i32", "5\n    - 2", 3),
]
REFUSED = [
    ("bool", "200u8 + 100u8 == 300"),
    ("i32", "(100i8 + 100i8).to_i32()"),
    ("i32", "(200u8 * 2u8).to_i32()"),
    ("i32", "std.i32.MIN % -1"),
    ("i32", "1i32 << 2u8"),
    ("u32", "1u32 << 32u32"),
    ("u16", "ROW[3]"),
    ("u8", "MASK.to_u8()"),
    ("str", '"\\X41"'),
    ("i32", "match 3i32 { 1 => 1 }"),
]


def written(rows) -> str:
    return PRELUDE + "".join(f"const C{i}: {row[0]} = {row[1]};\n" for i, row in enumerate(rows))


def values(text: str) -> dict:
    return {c.name: c.value for c in source.constants([text])}


def same(a, b) -> bool:
    if isinstance(b, float):
        return isinstance(a, float) and struct.pack("d", a) == struct.pack("d", b)
    return a is not None and a == b


@pytest.mark.parametrize("kind, expr, value", VALUES)
def test_the_value_of_blood(kind, expr, value):
    got = values(written([(kind, expr)]))["C0"]
    assert same(got, value), got


@pytest.mark.parametrize("kind, expr", REFUSED)
def test_what_blood_refuses_has_no_value(kind, expr):
    assert values(written([(kind, expr)]))["C0"] is None


@pytest.mark.parametrize(
    "expr",
    [
        "f(1i32)",
        "1i32 +",
        "1i32 2i32",
        "(1i32",
        "NOBODY",
        "AT.y",
        "ROW.0",
        "match 5i32 { n => n, 5i32 => 0 }",
        "match 5i32 { 1i32 | n => n }",
        "{ let n: i32 = 1; match 5i32 { n => n + 1 } }",
        "if true { 1 }",
        "loop { 1i32 }",
        "{ let a = 1; a; 2 }",
        "1i32 + 1u32",
        "-MASK",
        "Point { x: 1 }.x",
        "[] == []",
        "{ 1i32\n    -2 }",
    ],
)
def test_what_is_not_understood_has_no_value(expr):
    assert values(written([("i32", expr)])).get("C0") is None


def test_a_name_means_the_constant_of_its_namespace():
    got = source.constants(
        [
            "namespace s.a\nconst SIZE: i32 = 1\n",
            "const LATE: i32 = 100\n",
            "namespace s\nconst SIZE: i32 = 5\nconst TOTAL: i32 = SIZE + 10\nconst FAR: i32 = s.a.SIZE\n"
            "// const TOTAL: i32 = 0\nconst EARLY: i32 = LATE\nconst LATE: i32 = 1\n",
        ]
    )
    assert [(c.name, c.value) for c in got] == [
        ("SIZE", 1),
        ("LATE", 100),
        ("SIZE", 5),
        ("TOTAL", 15),
        ("FAR", 1),
        ("EARLY", 1),
        ("LATE", 1),
    ]


@pytest.mark.parametrize(
    "text, expected",
    [
        # Forward and backward references, chains, diamonds, and struct/array/tuple forward refs.
        ("const X: u32 = A | 2; const A: u32 = 1", {"X": 3, "A": 1}),
        ("const A: u32 = 1; const X: u32 = A | 2", {"A": 1, "X": 3}),
        ("const C: u32 = B << 1; const B: u32 = A + 1; const A: u32 = 2", {"C": 6, "B": 3, "A": 2}),
        (
            "const D: i32 = B + C; const B: i32 = A * 2; const C: i32 = A + 3; const A: i32 = 4",
            {"D": 15, "B": 8, "C": 7, "A": 4},
        ),
        (
            "const X: i32 = A.x; const A: Point = Point { x: B, y: 2 }; const B: i32 = 5\n"
            "struct Point { x: i32, y: i32 }",
            {"X": 5, "A": None, "B": 5},
        ),
        # Cycles stay unknown instead of recursing forever.
        ("const A: u32 = A", {"A": None}),
        ("const A: u32 = B; const B: u32 = A", {"A": None, "B": None}),
        ("const A: u32 = B; const B: u32 = C; const C: u32 = B", {"A": None, "B": None, "C": None}),
        # Unknown identifiers, type mismatches, overflow, division by zero, duplicates, and non-finite floats.
        ("const X: u32 = MISSING | 2", {"X": None}),
        ("const X: u32 = A + 1; const A: u32 = MISSING", {"X": None, "A": None}),
        ("const X: u32 = A | 2; const A: i32 = 1", {"X": None, "A": 1}),
        ("const X: u8 = A + 1; const A: u8 = 255", {"X": None, "A": 255}),
        ("const X: i32 = 10 / A; const A: i32 = 0", {"X": None, "A": 0}),
        ("const X: f64 = A; const A: f64 = 1.0 / 0.0", {"X": None, "A": None}),
        ("const X: u32 = A | 2; const A: u32 = 1; const A: u32 = 4", {"X": None, "A": 4}),
        # Forward reference does not leak caller locals into callee constant.
        ("const X: i32 = { let a: i32 = 5; A }; const A: i32 = a", {"X": None, "A": None}),
        # Shadowing self-cycle must not fall back to the root constant.
        ("const A: i32 = 10\nnamespace s\nconst X: i32 = A\nconst A: i32 = A + 1", {"A": None, "X": None}),
    ],
)
def test_forward_constant_references(text, expected):
    assert values(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("const T: ((i32, i32), i32) = ((1i32, 2i32), 3i32); const X: i32 = T.0.1", 2),
        ("const A: (i32, (i32, i32)) = (5, (6, 7)); const X: i32 = A.1.0", 6),
        ("const X: i32 = T.0.1; const T: ((i32, i32), i32) = ((1, 2), 3)", 2),
        ("const A: [(i32, i32); 2] = [(1, 2), (3, 4)]; const X: i32 = A[1].0", 3),
        ("const T: ((i32,), i32) = ((2,), 3); const X: i32 = T.0.0", 2),
        ("const T: ((i32, i32), i32) = ((1i32, 2i32), 3i32); const X: i32 = T.0.2", None),
        ("const T: ((i32, i32), i32) = ((1i32, f()), 3i32); const X: i32 = T.0.0", None),
    ],
)
def test_a_field_of_a_nested_tuple_constant(text, expected):
    assert values(text)["X"] == expected


def test_cross_namespace_forward_references():
    got = source.constants(
        [
            "namespace a\nconst X: u32 = b.A | 2\n",
            "namespace b\nconst A: u32 = C\nconst C: u32 = 1\n",
        ]
    )
    assert [(c.name, c.value) for c in got] == [("X", 3), ("A", 1), ("C", 1)]


def test_deep_reversed_chain_does_not_poison_earlier_constants():
    n = 1200
    text = "".join(f"const C{i}: i32 = C{i - 1} + 1\n" for i in range(n, 0, -1)) + "const C0: i32 = 1\n"
    got = values(text)
    assert got["C0"] == 1
    assert got[f"C{n}"] is None


@pytest.mark.parametrize(
    "expr, expected",
    [
        # Typed float vs unsuffixed float literal: both sides adopt the typed float width.
        ("0.1f32 == 0.1", True),
        ("0.1 == 0.1f32", True),
        ("0.1f32 != 0.1", False),
        ("0.1f32 == 0.2", False),
        ("1.0f32 < 2.0", True),
        ("2.0f32 < 1.0", False),
        ("1.0f32 <= 1.0", True),
        ("2.0f32 > 1.0", True),
        ("1.0f32 > 2.0", False),
        ("1.0f32 >= 1.0", True),
        ("0.1f64 == 0.1", True),
        ("0.1 == 0.1f64", True),
        # f32 rounding semantics where comparing f32 against f64 in Python would differ.
        ("0.1f32 == 0.100000001", True),
        ("16777216.0f32 == 16777217.0", True),
        ("0.1f32 + 0.2 == 0.3", True),
        ("0.0f32 == -0.0", True),
        ("-0.1f32 == -0.1", True),
        ("-(0.1f32) == -(0.1)", True),
        ("0.1f32 == 0.1 + 0.0", True),
        ("0.1f32 == { let a = 0.1; a }", True),
        ("std.f32.NAN == 0.0", False),
        ("std.f32.NAN != 0.0", True),
        ("std.f32.NAN < 0.0", False),
        ("std.f32.INFINITY > 1.0", True),
        # Mismatched widths, int/float mixes, both untyped, and non-finite literals stay unchecked.
        ("0.1f32 == 0.1f64", None),
        ("0.1f64 == 0.1f32", None),
        ("0.1f32 == 1", None),
        ("1 == 0.1f32", None),
        ("1i32 == 0.1", None),
        ("0.1 == 0.1", None),
        ("0.1f32 == 1e39", None),
        ("0.1f64 == 1e400", None),
    ],
)
def test_float_comparison_with_untyped_literal(expr, expected):
    got = values(written([("bool", expr)]))["C0"]
    assert got is None if expected is None else same(got, expected)


# Blood has these methods too. `check` does not compute them: no bindings that we found use one.
METHODS = [
    (line.split(": ")[0], x)
    for line in """
u8: 1u8.wrapping_neg() 1u8.wrapping_add(1u8) 1u8.wrapping_sub(1u8) 1u8.wrapping_mul(1u8) 1u8.saturating_add(1u8)
u8: 1u8.saturating_mul(1u8) 1u8.popcount() 1u8.leading_zeros() 1u8.trailing_zeros() 1u8.swap_bytes()
u8: 1u8.reverse_bits() 1u8.rotate_left(1u8) 1u8.rotate_right(1u8) std.num.min(1u8,2u8) (-1i8).unsigned_abs()
i32: 1i32.abs() -1i32.abs() 1i32.saturating_sub(1i32) std.num.max(1i32,2i32) std.num.clamp(1i32,2i32,3i32)
bool: 1.0f64.is_nan() 1.0f64.is_infinite() 1.0f64.is_finite()
f32: 1.5f32.abs() 4.0f32.sqrt() 2.0f32.sin() 2.0f32.pow(2.0f32)
f64: 1.5f64.abs() 1.5f64.copysign(1.0) 1.5f64.signum() 1.5f64.min(2.0) 1.5f64.max(2.0) 1.5f64.minimum(2.0)
f64: 1.5f64.maximum(2.0) 1.5f64.clamp(0.0,1.0) 4.0f64.sqrt() 1.5f64.fma(2.0,1.0) 1.5f64.rem_euclid(2.0)
f64: 1.5f64.ceil() 1.5f64.trunc() 1.5f64.fract() 1.5f64.round() 1.5f64.round_ties_even()
f64: 0.0f64.sin() 0.0f64.cos() 0.0f64.tan() 0.0f64.asin() 1.0f64.acos() 0.0f64.atan() 0.0f64.sinh() 0.0f64.cosh()
f64: 0.0f64.tanh() 0.0f64.atan2(1.0) 3.0f64.hypot(4.0) 0.0f64.exp() 3.0f64.exp2() 0.0f64.expm1() 1.0f64.ln()
f64: 8.0f64.log2() 100.0f64.log10() 0.0f64.log1p() 0.0f64.erf() 0.0f64.erfc() 2.0f64.pow(3.0) 8.0f64.cbrt()
f64: 2.0f64.lerp(10.0,0.25) 0.0f64.smoothstep(1.0,0.5)
""".strip().split("\n")
    for x in line.split(" ")[1:]
]
WITH_ONE = [
    ("i32", "FIRST + 1"),
    ("i32", "1i32.abs() + 1"),
    ("i32", "[1i32, 2i32.abs()][0]"),
    ("u64", "[1i32.abs()].len()"),
    ("i32", "if 1.0f64.is_finite() { 1 } else { 2 }"),
    ("i32", "if true { 1i32.abs() } else { 2 }"),
    ("i32", "match 1i32.abs() { 1i32 => 1, _ => 2 }"),
    ("i32", "{ let a = 1i32.abs(); a }"),
    ("bool", "1i32.abs() == 1"),
]


def test_a_method_that_is_not_computed_is_unchecked(tmp_path):
    """Never correct or incorrect, whatever C says, and nor is what uses it."""
    rows = [("i32", "(-5i32).abs()"), *METHODS, *WITH_ONE]
    names = ["FIRST", *(f"C{i}" for i in range(1, len(rows)))]
    text = "".join(f"const {name}: {kind} = {x}\n" for name, (kind, x) in zip(names, rows, strict=True))
    (tmp_path / "m.blood").write_text(text + "const LAST: i32 = 3\n")
    for value in ("1", "1.5", "77"):
        (tmp_path / "m.h").write_text("".join(f"#define {name} {value}\n" for name in names) + "#define LAST 3\n")
        out = check(str(tmp_path / "m.h"), [str(tmp_path / "m.blood")], [], [], [], [])
        assert [e["constant"] for e in out["unchecked"]] == names, out
        assert ([e["constant"] for e in out["correct"]], out["incorrect"]) == (["LAST"], [])


@needs_blood
def test_blood_computes_what_check_does_not(tmp_path):
    out = blood(tmp_path, written(METHODS) + 'test "value" {\n    assert C0 == C0\n}\n', "test")
    assert out.startswith("0\n"), out


def test_a_variant_is_not_a_string():
    assert values(PRELUDE)["KIND"] is None


@pytest.mark.parametrize("subject, expected", [("O.S(3i32)", 3), ("O.N", 0)])
def test_a_match_can_bind_an_enum_payload(subject, expected):
    text = f"enum O {{ S(i32), N }}\nconst X: i32 = match {subject} {{ O.S(x) => x, O.N => 0i32 }}\n"
    assert values(text)["X"] == expected


def test_a_struct_enum_payload_is_not_assumed_to_be_empty():
    text = "enum O { S { value: i32 }, N }\nconst X: i32 = match O.N { O.S => 1i32, O.N => 0i32 }\n"
    assert values(text)["X"] is None


def test_payload_enums_are_still_uncompared():
    enums = source.read(["enum O { S(i32), N }\n"])[2]
    assert enums["O"].problem == "enum has payload variants"


def test_a_match_with_the_wrong_enum_payload_arity_is_unknown():
    text = "enum O { S(i32), N }\nconst X: i32 = match O.S(3i32) { O.S() => 0i32, O.N => 0i32 }\n"
    assert values(text)["X"] is None


@pytest.mark.parametrize(
    "expr", ["9" * 200_000, "(" * 50_000, "1 + " * 50_000 + "1", "{ let a = " * 2000, "-" * 50_000 + "1"]
)
def test_a_huge_constant_does_not_stop_check(expr):
    start = time.process_time()
    assert values(f"const BIG: i64 = {expr}\nconst NEXT: i64 = 2\n")["BIG"] in (None, 50_001)
    assert time.process_time() - start < 5


def blood(tmp_path, text: str, *command: str) -> str:
    (tmp_path / "src").mkdir()
    (tmp_path / "src/values.blood").write_text("namespace values\n" + text)
    (tmp_path / "package.blood").write_text('Package {\n    name: "values"\n    version: "0.0.1"\n}\n')
    r = subprocess.run(["blood", "--db", ".store", *command], cwd=tmp_path, capture_output=True, text=True)
    return f"{r.returncode}\n{r.stdout}{r.stderr}"


def literal(kind: str, value) -> str:
    if kind in ("f32", "f64"):
        return f"{int.from_bytes(struct.pack('>f' if kind == 'f32' else '>d', value))}u{kind[1:]}"
    return str(value).lower() if kind == "bool" else f"({value}{kind})"


@needs_blood
def test_blood_has_these_values(tmp_path):
    lines = [
        f"    assert C{i}{'.to_bits()' if kind[0] == 'f' else ''} == {literal(kind, value)}\n"
        for i, (kind, _, value) in enumerate(VALUES)
    ]
    out = blood(tmp_path, f'{written(VALUES)}\ntest "values" {{\n{"".join(lines)}}}\n', "test")
    assert out.startswith("0\n"), out


@needs_blood
@pytest.mark.parametrize("kind, expr", REFUSED)
def test_blood_refuses_these(kind, expr, tmp_path):
    out = blood(tmp_path, written([(kind, expr)]) + 'test "value" {\n    assert C0 == C0\n}\n', "test")
    assert not out.startswith("0\n") and "C0" in out, out


def test_a_constant_of_payload_enum_type_is_unchecked():
    text = "enum O { S(i32), N }\nconst X: O = O.S(3i32)\n"
    assert values(text)["X"] is None


def test_a_match_takes_the_first_arm_that_matches():
    text = "enum O { S(i32), N }\n"
    text += "const X: i32 = match O.S(3i32) { _ => 1i32, O.S(x) => x, O.N => 0i32 }\n"
    assert values(text)["X"] == 1


@pytest.mark.parametrize(
    "expr, expected",
    [
        ("{ let p = P { x: 5i32, ..B }; p.x + p.y }", 7),
        ("{ let p = P { y: 5i32, ..B }; p.x + p.y }", 6),
        ("{ let p = P { ..B }; p.x }", 1),
    ],
)
def test_a_struct_update_takes_the_other_fields_from_its_base(expr, expected):
    text = "struct P { x: i32, y: i32 }\nconst B: P = P { x: 1i32, y: 2i32 };\n"
    assert values(text + f"const X: i32 = {expr};\n")["X"] == expected


@pytest.mark.parametrize(
    "expr",
    [
        "{ let p = P { z: 1i32, ..B }; p.x }",
        "{ let p = P { x: 5i32, ..MISSING }; p.x }",
        "{ let p = P { ..B, x: 5i32 }; p.x }",
    ],
)
def test_an_invalid_struct_update_has_no_value(expr):
    text = "struct P { x: i32, y: i32 }\nconst B: P = P { x: 1i32, y: 2i32 };\n"
    assert values(text + f"const X: i32 = {expr};\n")["X"] is None


@pytest.mark.parametrize(
    "expr, expected",
    [
        ("{ let P { x, y } = P { x: 1i32, y: 2i32 }; x + y }", 3),
        ("{ let P { y, x } = P { x: 1i32, y: 2i32 }; x - y }", -1),
    ],
)
def test_a_struct_destructured_by_let(expr, expected):
    text = "struct P { x: i32, y: i32 }\nconst X: i32 = " + expr + "\n"
    assert values(text)["X"] == expected


def test_check_computes_a_struct_destructured_by_let(tmp_path):
    (tmp_path / "m.blood").write_text(
        "struct P { x: i32, y: i32 }\nconst X: i32 = { let P { x, y } = P { x: 1i32, y: 2i32 }; x + y }\n"
    )
    (tmp_path / "m.h").write_text("#define X 3\n")
    out = check(str(tmp_path / "m.h"), [str(tmp_path / "m.blood")], [], [], [], [])
    assert [e["constant"] for e in out["correct"]] == ["X"], out
    assert out["unchecked"] == [], out


def test_a_struct_pattern_binds_its_fields():
    text = "struct P { x: i32 }\nconst X: i32 = match (P { x: 4i32 }) { P { x } => x }\n"
    assert values(text)["X"] == 4


def test_a_struct_pattern_does_not_change_the_type_of_another_arm():
    text = "struct P { x: i32 }\nconst Q: P = P { x: 0i32 }\n"
    expr = "{ let x = 1i64; let y = match (P { x: 4i32 }) { Q => x, P { x } => 1 }; (y << 31) < 0 }"
    assert values(text + f"const X: bool = {expr}\n")["X"] == 0


def test_a_struct_pattern_in_a_tuple_match_is_unchecked():
    text = "struct P { x: i32 }\n"
    text += "const X: i32 = match (P { x: 4i32 }, 1i32) { (P { x }, 1i32) => x, _ => 0i32 }\n"
    assert values(text)["X"] is None


def test_a_match_binding_does_not_take_type_from_an_outer_local():
    text = (
        "enum E { A(f32), B }\n"
        "const X: bool = { let x: f64 = 0.0; (match E.B { E.A(x) => x, n => 0.1 }).to_bits() == 0x3DCCCCCDu32 }\n"
        "const Y: bool = { let x: f64 = 0.0; (match E.B { E.A(x) => x, _ => 0.1 }).to_bits() == 0x3DCCCCCDu32 }\n"
    )
    assert values(text) == {"X": None, "Y": None}


def test_check_computes_a_tuple_destructured_by_let(tmp_path):
    (tmp_path / "m.blood").write_text("const X: i32 = { let (a, b) = (1i32, 2i32); a + b }\n")
    (tmp_path / "m.h").write_text("#define X 3\n")
    out = check(str(tmp_path / "m.h"), [str(tmp_path / "m.blood")], [], [], [], [])
    assert [e["constant"] for e in out["correct"]] == ["X"], out
    assert out["unchecked"] == [], out
