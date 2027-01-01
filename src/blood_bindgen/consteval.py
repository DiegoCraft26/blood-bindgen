"""Evaluate the constant expressions of Blood.

`Parser` reads the tokens of an expression into nested tuples, and `Evaluator` computes them as Blood does, with a type
for every value. What either does not know raises Unknown, and the constant stays unchecked: no value is a guess.
"""

import math
import operator
import re
import struct
from dataclasses import dataclass, field
from fractions import Fraction


class Unknown(Exception):
    """No constant expression, or one that is not read here."""


class Untyped(Unknown):
    """A literal takes its type from its place, and this place has none."""


@dataclass(frozen=True)
class Type:
    name: str  # "[]" for a slice or array, "()" for a tuple, "fn", or the name without std.ffi.
    args: tuple = ()  # element, members, type arguments, or ((mode, type), ...) of a fn
    extra: object = None  # array length, or result of a fn


@dataclass(frozen=True)
class Value:
    type: Type
    data: object  # {field: Value} of a struct, Values of a tuple or array (one if it repeats), or a Variant


@dataclass(frozen=True)
class Variant:
    name: str
    payload: tuple[Value, ...]


@dataclass
class Scope:
    """What an expression can name, by full name with a dot in front. None is a name whose meaning is not known."""

    values: dict[str, Value | tuple | None] = field(default_factory=dict)
    structs: dict[str, tuple[Type, dict[str, Type]] | None] = field(default_factory=dict)
    enums: dict[str, tuple[Type, set[str]] | None] = field(default_factory=dict)
    enum_payloads: dict[str, dict[str, tuple[Type, ...] | None]] = field(default_factory=dict)
    space: str = ""  # the namespace

    def find(self, table: dict, name: str):
        """Blood looks in the namespace, and then from the root."""
        for full in (f"{self.space}.{name}", f".{name}"):
            if full in table:
                if table is self.values and isinstance(entry := table[full], tuple):
                    table[full], before, self.space = None, self.space, entry[2]
                    try:
                        table[full] = evaluate(entry[0], entry[1], self)
                    except RecursionError:
                        table[full] = entry
                        raise
                    finally:
                        self.space = before
                if table[full] is None:
                    raise Unknown
                return table[full]
        return None


BITS = {f"{sign}{size}": size for sign in "iu" for size in (8, 16, 32, 64)} | {"isize": 64, "usize": 64}
FLOATS = ("f32", "f64")
BOOL, STR, U8, U64 = Type("bool"), Type("str"), Type("u8"), Type("u64")

NUMBER = re.compile(
    r"(0x[\da-f]+(?:_+[\da-f]+)*(?:(?:\.[\da-f]*)?p[-+]?\d+)?|0o[0-7]+(?:_+[0-7]+)*|0b[01]+(?:_+[01]+)*"
    r"|\d+(?:_+\d+)*(?:\.\d+(?:_+\d+)*)?(?:e[-+]?\d+(?:_+\d+)*)?)([iu](?:8|16|32|64|size)|f32|f64)?",
    re.I,
)
ESCAPE = re.compile(r"\\x([\da-fA-F]{2})|\\u\{([\da-fA-F]+)\}|\\(.)|\$([${a-zA-Z_])", re.S)
PLAIN = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", '"': '"', "\\": "\\", "'": "'"}


def quoted(token: str) -> str | None:
    """The text of a string literal, plain or raw, but not of a `\"""` block."""
    m = re.fullmatch(r'(?!""")(?:r(\#*))?"(.*)"(?(1)\1)', token, re.S)
    return m[2] if m else None


def unescape(text: str, of_bytes: bool = False) -> str:
    """The characters of a literal. One of a byte string stands for a byte."""

    def one(m: re.Match) -> str:
        code = int(m[1] or m[2] or "0", 16)
        if of_bytes and (m[2] or m[4]):
            if m[2]:
                raise Unknown
            return m[0]
        if m[1] and code > 127 and not of_bytes or m[3] and m[3] not in PLAIN or m[4] and m[4] != "$":
            raise Unknown  # `${...}` is an expression
        return chr(code) if m[1] or m[2] else PLAIN[m[3]] if m[3] else "$"

    try:
        text.encode("ascii" if of_bytes else "utf-8")
        text = ESCAPE.sub(one, text)
        text.encode()
    except (ValueError, OverflowError):  # past the last code point, or half of a pair
        raise Unknown from None
    return text


# How tight each operator binds. `|` can start a line, but `-x` at the start of one is a new expression.
RANK = {
    op: rank
    for rank, ops in enumerate(
        ["||", "&&", "== !=", "< <= > >=", "|", "^", "&", "<< >>", "+ -", "* / %"],
    )
    for op in ops.split()
}
COMPARE = {
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}


class Parser:
    """Reads one expression from `source.Tokens`, and leaves it after the last token."""

    def __init__(self, tokens):
        self.t = tokens
        self.header = False  # in the head of an `if` or a `match`, `{` starts its body

    def glued(self, at: int) -> bool:
        return not self.t.gap(at)

    def expect(self, token: str):
        if not self.t.accept(token):
            raise Unknown

    def inside(self, read, header: bool = False):
        """What `read` gives between brackets, where a struct literal can stand again, or in a header."""
        before, self.header = self.header, header
        found = read()
        self.header = before
        return found

    def listed(self, close: str, read) -> tuple[list, bool]:
        """What is between commas, and whether a comma ends it."""
        found, comma = [], False
        while not self.t.accept(close):
            if found and not comma:
                raise Unknown
            found.append(self.inside(read))
            comma = self.t.accept(",")
        return found, comma

    def operator(self) -> str:
        at, one = self.t.at, self.t.peek()
        two = "".join(self.t.items[at : at + 2]) if self.glued(at + 1) else one
        if one == "-" and "\n" in self.t.gap(at) and self.glued(at + 1):
            return ""
        return next((op for op in (two, one) if op in RANK), "")

    def expression(self, floor: int = 0) -> tuple:
        left = self.cast()
        while (op := self.operator()) and RANK[op] >= floor:
            self.t.at += len(op)
            left = (op, left, self.expression(RANK[op] + 1))
            if op in COMPARE and RANK.get(self.operator()) == RANK[op]:
                raise Unknown
        return left

    def cast(self) -> tuple:
        node = self.unary()
        while self.t.accept("as"):
            node = ("as", node, self.t.take())
        return node

    def unary(self) -> tuple:
        for op in "-~!+":
            if self.t.accept(op):
                if op == "-" and self.t.peek()[:1].isdigit():  # the sign is of the literal, before its methods
                    _, number, suffix = self.number()
                    return self.postfix(("number", -number, suffix))
                return "unary", op, self.unary()
        return self.postfix(self.primary())

    def postfix(self, node: tuple) -> tuple:
        while True:
            if self.t.accept("."):
                for name in self.t.take().replace("r#", "").split("."):
                    node = ("field", node, name)
                node = self.call(node)
            elif self.t.peek() == "[" and "\n" not in self.t.gap(self.t.at):
                self.t.take()
                node = ("index", node, self.inside(self.expression))
                self.expect("]")
            else:
                return node

    def call(self, node: tuple) -> tuple:
        if self.t.peek() != "(" or "\n" in self.t.gap(self.t.at):
            return node
        self.t.take()
        return ("call", node, self.listed(")", self.expression)[0])

    def number(self) -> tuple:
        """A number is several tokens, as in `1`, `.`, `5e`, `-`, `3`."""
        start = end = self.t.at
        while end < min(start + 5, len(self.t.items)) and (end == start or self.glued(end)):
            end += 1
        items = self.t.items[start:end]
        m = NUMBER.match("".join(items))
        while m and self.t.at < end and len("".join(items[: self.t.at - start])) < m.end():
            self.t.at += 1
        if not m or len("".join(items[: self.t.at - start])) != m.end():
            raise Unknown
        digits, suffix = m[1].replace("_", "").lower(), (m[2] or "").lower()
        base = {"0x": 16, "0o": 8, "0b": 2}.get(digits[:2], 10)  # `010` is ten
        try:
            if base == 16 and "p" in digits:
                return "number", float.fromhex(digits), suffix
            if base == 10 and re.search(r"[.e]", digits):
                return "number", float(digits), suffix
            if (whole := int(digits, base)) >> 1023:
                raise Unknown  # more than a float holds
            return "number", whole, suffix
        except (ValueError, OverflowError):
            raise Unknown from None

    def primary(self) -> tuple:
        token = self.t.peek()
        if token[:1].isdigit():
            return self.number()
        if not token:
            raise Unknown
        self.t.take()
        if token == "(":
            items, comma = self.listed(")", self.expression)
            return items[0] if len(items) == 1 and not comma else ("tuple", items)
        if token == "[":
            return self.array()
        if token == "{":
            return self.inside(self.block)
        if token == "if":
            return self.condition()
        if token == "match":
            return self.match()
        if token == "loop":
            return self.loop()
        if token in ("true", "false"):
            return "known", Value(BOOL, token == "true")
        if token == "b" and quoted(self.t.peek()) is not None and self.glued(self.t.at):
            return "bytes", unescape(quoted(self.t.take()), of_bytes=True).encode("latin-1")
        if token[0] == "'" and len(letter := unescape(token[1:-1])) == 1 and letter.isascii():
            return "number", ord(letter), ""
        if (inside := quoted(token)) is not None:
            return "known", Value(STR, inside if token[0] == "r" else unescape(inside))
        if not re.match(r"[^\W\d]", token):
            raise Unknown
        node, *names = token.replace("r#", "").split(".")
        node = ("name", node)
        for name in names:
            node = ("field", node, name)
        if self.t.peek() == "{" and not self.header:
            self.t.take()
            return "struct", token.replace("r#", ""), self.listed("}", self.member)[0]
        return self.call(node)

    def member(self) -> tuple:
        if self.t.items[self.t.at : self.t.at + 2] == [".", "."]:
            self.t.at += 2
            return "..", self.expression()
        name = self.t.take().removeprefix("r#")
        self.expect(":")
        return name, self.expression()

    def array(self) -> tuple:
        if self.t.accept("]"):
            return "array", []
        first = self.inside(self.expression)
        if self.t.accept(";"):
            count = self.inside(self.expression)
            self.expect("]")
            return "repeat", first, count
        if self.t.accept(","):
            return "array", [first, *self.listed("]", self.expression)[0]]
        self.expect("]")
        return "array", [first]

    def block(self) -> tuple:
        """After its `{`: some `let`, and a value."""
        lets = []
        while self.t.accept("let"):
            name, kind, fields = "", "", None
            if self.t.accept("("):
                fields = [x.removeprefix("r#") for x in self.listed(")", self.t.take)[0]]
            else:
                name, kind = self.t.take(), self.t.take() if self.t.accept(":") else ""
                if self.t.accept("{"):
                    fields = [x.removeprefix("r#") for x in self.listed("}", self.t.take)[0]]
            self.expect("=")
            lets.append((name, kind, fields, self.expression()))
            if not self.t.accept(";") and "\n" not in self.t.gap(self.t.at):
                raise Unknown
        final = self.expression()
        self.expect("}")
        return "block", lets, final

    def loop(self) -> tuple:
        self.expect("{")
        self.expect("break")
        value = self.expression()
        self.t.accept(";")
        self.expect("}")
        return "loop", value

    def condition(self) -> tuple:
        test = self.inside(self.expression, header=True)
        self.expect("{")
        then = self.inside(self.block)
        self.expect("else")
        if self.t.accept("if"):
            return "if", test, then, self.condition()
        self.expect("{")
        return "if", test, then, self.inside(self.block)

    def match(self) -> tuple:
        value, arms = self.inside(self.expression, header=True), []
        self.expect("{")
        while not self.t.accept("}"):
            patterns = [self.pattern()]
            while self.t.accept("|"):
                patterns.append(self.pattern())
            self.expect("="), self.expect(">")
            arms.append((patterns, self.inside(self.expression)))
            self.t.accept(",")
        return "match", value, arms

    def pattern(self) -> tuple:
        """A literal, a constant, a tuple, a variant or a struct. `_` is a name like any other."""
        if self.t.items[self.t.at + 1 : self.t.at + 2] == ["{"] and re.match(r"[^\W\d]", self.t.peek()):
            name = self.t.take().replace("r#", "")
            self.t.take()
            fields = [f.removeprefix("r#") for f in self.listed("}", self.t.take)[0]]
            return "struct_pattern", name, fields
        if self.t.accept("("):
            items, comma = self.listed(")", self.pattern)
            return ("tuple", items) if len(items) != 1 or comma else items[0]
        node = self.unary()
        if node[0] == "call" and dotted(node[1]):
            return node
        if node[0] not in ("number", "known", "name", "field"):
            raise Unknown
        return node


def fit(kind: str, number: float) -> float:
    """What a float type holds. Arithmetic gives one NaN, whatever its operands."""
    if math.isnan(number):
        return math.nan
    try:
        return struct.unpack("<f", struct.pack("<f", number))[0] if kind == "f32" else number
    except OverflowError:
        return math.copysign(math.inf, number)


def nearest(kind: str, exact: Fraction) -> float:
    """Rounds once: from an f64 to an f32 is a second time, and that can tip a tie."""
    try:
        number = float(exact)
    except OverflowError:
        return math.inf if exact > 0 else -math.inf
    if kind == "f32" and number != exact and not struct.pack("<d", number)[0] & 1:
        number = math.nextafter(number, math.inf if exact > number else -math.inf)
    return fit(kind, number)


def bounds(kind: str) -> tuple[int, int]:
    size = BITS[kind]
    return (-(1 << size - 1), (1 << size - 1) - 1) if kind[0] == "i" else (0, (1 << size) - 1)


def wrap(kind: str, number: int) -> int:
    low, high = bounds(kind)
    return (number - low) % (high - low + 1) + low


def divide(a: float, b: float) -> float:
    if b:
        return a / b
    return math.copysign(math.inf, a) * math.copysign(1.0, b) if a else math.nan


def remainder(a: float, b: float) -> float:
    return math.fmod(a, b) if b and math.isfinite(a) else math.nan


FLOAT_CONSTANTS = {
    "PI": math.pi,
    "E": math.e,
    "TAU": math.tau,
    "NAN": math.nan,
    "INFINITY": math.inf,
    "NEG_INFINITY": -math.inf,
}
FLOAT_BITS = {  # of an f32 and an f64
    "MAX": (0x7F7FFFFF, 0x7FEFFFFFFFFFFFFF),
    "MIN": (0xFF7FFFFF, 0xFFEFFFFFFFFFFFFF),
    "MIN_POSITIVE": (0x00800000, 0x0010000000000000),
    "EPSILON": (0x34000000, 0x3CB0000000000000),
}


def from_bits(kind: str, bits: int) -> float:
    if kind == "f32" and bits & 0x7FC00000 == 0x7F800000 and bits & 0x3FFFFF:
        raise Unknown  # Python cannot hold a signaling NaN of 32 bits
    size, code = ("<I", "<f") if kind == "f32" else ("<Q", "<d")
    return struct.unpack(code, struct.pack(size, bits))[0]


def dotted(node: tuple) -> list[str]:
    """The names of `a.b.c`, or nothing if it is another expression."""
    if node[0] == "name":
        return [node[1]]
    return (owner := dotted(node[1])) and [*owner, node[2]] if node[0] == "field" else []


ARITHMETIC = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "&": operator.and_,
    "|": operator.or_,
    "^": operator.xor,
}


class Evaluator:
    def __init__(self, scope: Scope):
        self.scope = scope
        self.locals: dict[str, object] = {}  # Values, and (node, locals) of a `let` that has no type yet
        self.finite = True

    def value(self, node: tuple, want: Type | None = None) -> Value:
        """`want` is the type that the place of the expression asks for: a literal takes it."""
        kind, *parts = node
        found = self.binary(*node, want) if kind in RANK else getattr(self, f"on_{kind}")(*parts, want)
        if want and found.type != want:
            raise Unknown
        self.finite &= found.type.name not in FLOATS or math.isfinite(found.data)
        return found

    def attempt(self, node: tuple, want: Type | None = None) -> Value | None:
        try:
            return self.value(node, want)
        except Untyped:
            return None

    def same(self, nodes: list, want: Type | None = None) -> list[Value]:
        """The values of expressions of one type: the first that states it gives it to the literals."""
        found = [self.attempt(node, want) for node in nodes]
        want = next((v.type for v in found if v), None)
        if not want:
            raise Untyped
        if any(v and v.type != want for v in found):
            raise Unknown
        return [v or self.value(node, want) for node, v in zip(nodes, found, strict=True)]

    def equal(self, a: Value, b: Value) -> bool:
        if a.type.name not in ("[]", "()"):
            if a.type.name not in (*BITS, *FLOATS, "bool", "str"):
                raise Unknown
            return a.data == b.data
        if a.type.name == "[]" and a.type.args[0] is None:
            raise Unknown
        count = a.type.extra if a.type.name == "[]" else len(a.data)

        def at(v: Value, i: int) -> Value:
            return Value(U8, v.data[i]) if isinstance(v.data, bytes) else v.data[i if len(v.data) > 1 else 0]

        return all(self.equal(at(a, i), at(b, i)) for i in range(count))

    def on_number(self, number, suffix, want):
        kind = suffix or want and want.name
        if not kind:
            raise Untyped
        if kind in FLOATS and (suffix or isinstance(number, float)):
            number = fit(kind, float(number))
            if math.isfinite(number):
                return Value(Type(kind), number)
        elif kind in BITS and isinstance(number, int) and bounds(kind)[0] <= number <= bounds(kind)[1]:
            return Value(Type(kind), number)
        raise Unknown

    def on_known(self, value, want):
        return value

    def on_bytes(self, data, want):
        return Value(Type("[]", (U8,), len(data)), data)

    def on_array(self, nodes, want):
        element = want.args[0] if want and want.name == "[]" else None
        found = self.same(nodes, element) if nodes else []
        return Value(Type("[]", (found[0].type if found else element,), len(found)), found)

    def on_repeat(self, node, count, want):
        if node[0] != "number" or count[0] != "number" or not (length := self.value(count, U64).data):
            raise Unknown
        found = self.value(node, want.args[0] if want and want.name == "[]" else None)
        return Value(Type("[]", (found.type,), length), [found])

    def on_index(self, node, at, want):
        array, at = self.value(node), self.attempt(at) or self.value(at, U64)
        if array.type.name != "[]" or at.type.name[0] != "u" or at.data >= array.type.extra:
            raise Unknown
        if isinstance(array.data, bytes):
            return Value(U8, array.data[at.data])
        return array.data[at.data if len(array.data) > 1 else 0]

    def on_tuple(self, nodes, want):
        kinds = want.args if want and len(want.args) == len(nodes) else [None] * len(nodes)
        found = [self.value(node, kind) for node, kind in zip(nodes, kinds, strict=True)]
        return Value(Type("()", tuple(v.type for v in found)), found)

    def on_struct(self, name, members, want):
        kind, fields = self.scope.find(self.scope.structs, name) or (None, {})
        base = members[-1] if members and members[-1][0] == ".." else None
        given = members[:-1] if base else members
        names = {n for n, _ in given}
        if not kind or ".." in names or len(names) != len(given):
            raise Unknown
        if not (names <= fields.keys() and (base or names == fields.keys())):
            raise Unknown
        data = self.value(base[1], kind).data if base else {}
        if not isinstance(data, dict):
            raise Unknown
        data = {**data, **{n: self.value(node, fields[n]) for n, node in given}}
        if data.keys() != fields.keys():
            raise Unknown
        return Value(kind, data)

    def on_name(self, name, want):
        found = self.locals.get(name)
        if isinstance(found, tuple):
            if not want:
                raise Untyped
            node, there = found
            found = self.locals[name] = self.within(there, node, want)
        return found or self.named([name])

    def on_field(self, owner, name, want):
        names = dotted(("field", owner, name))
        if names and names[0] not in self.locals and (found := self.named(names, missing=None)):
            return found
        found = self.value(owner)
        if isinstance(found.data, dict) and name in found.data:
            return found.data[name]
        if found.type.name == "()" and name.isdecimal() and int(name) < len(found.data):
            return found.data[int(name)]
        raise Unknown

    def named(self, names: list[str], missing=Unknown) -> Value | None:
        """A constant, a variant of an enum, or a limit of a number."""
        if found := self.scope.find(self.scope.values, ".".join(names)):
            return found
        kind, variants = self.scope.find(self.scope.enums, ".".join(names[:-1])) or (None, ())
        payloads = self.scope.find(self.scope.enum_payloads, ".".join(names[:-1])) or {}
        if names[-1] in variants and names[-1] not in payloads:
            return Value(kind, names[-1])
        kind, name = names[-2:] if len(names) == 2 or len(names) == 3 and names[0] == "std" else ("", "")
        if kind in BITS and (name in ("MIN", "MAX") or name[:4] in ("MIN_", "MAX_") and name[4:].lower() in BITS):
            short = kind if name in ("MIN", "MAX") else name[4:].lower()
            low, high = bounds(short)
            value = bounds(kind)[name.startswith("MAX")]
            if low <= value <= high:
                return Value(Type(short), value)
        if kind in FLOATS and name in FLOAT_CONSTANTS:
            return Value(Type(kind), fit(kind, FLOAT_CONSTANTS[name]))
        if kind in FLOATS and name in FLOAT_BITS:
            return Value(Type(kind), from_bits(kind, FLOAT_BITS[name][kind == "f64"]))
        if missing:
            raise missing
        return None

    def on_call(self, callee, args, want):
        names = dotted(callee)
        if not names or names[0] in self.locals:
            names = []
        if len(names) > 1:
            enum = self.scope.find(self.scope.enums, ".".join(names[:-1]))
            payloads = self.scope.find(self.scope.enum_payloads, ".".join(names[:-1])) or {}
            if enum and names[-1] in payloads:
                kind, _ = enum
                types = payloads[names[-1]]
                if types is None:
                    raise Unknown
                if len(args) != len(types):
                    raise Unknown
                return Value(
                    kind,
                    Variant(names[-1], tuple(self.value(node, type_) for node, type_ in zip(args, types, strict=True))),
                )
        if names[-1:] == ["from_bits"] and names[:-1] in (["f32"], ["f64"], ["std", "f32"], ["std", "f64"]):
            kind = names[-2]
            if len(args) != 1:
                raise Unknown
            return Value(Type(kind), from_bits(kind, self.value(args[0], Type("u" + kind[1:])).data))
        if callee[0] != "field":
            raise Unknown
        return self.method(self.value(callee[1]), callee[2], args)

    def method(self, owner: Value, name: str, args: list) -> Value:
        kind, x = owner.type.name, owner.data
        if kind == "str" and name == "byte" and len(args) == 1:
            index = self.value(args[0], U64).data
            data = x.encode()
            if index >= len(data):
                raise Unknown
            return Value(U8, data[index])
        if name == "len" and not args and kind in ("str", "[]"):
            return Value(U64, len(x.encode()) if kind == "str" else owner.type.extra)
        if kind in FLOATS and name == "floor" and not args and math.isfinite(x):
            return Value(owner.type, x if x == 0 else x // 1)
        if kind in (*BITS, *FLOATS) and name.startswith("to_") and not args:
            return self.convert(kind, x, name[3:])
        raise Unknown

    def convert(self, kind: str, x: int | float, target: str) -> Value:
        if target == "bits" and kind in FLOATS:
            code, size = ("<f", "<I") if kind == "f32" else ("<d", "<Q")
            return Value(Type("u" + kind[1:]), struct.unpack(size, struct.pack(code, x))[0])
        if target in FLOATS and target != kind:
            return Value(Type(target), fit(target, x) if kind in FLOATS else nearest(target, Fraction(x)))
        if target not in BITS or target == kind or not math.isfinite(x):
            raise Unknown
        if kind in FLOATS and wrap(target, math.trunc(x)) != math.trunc(x):
            raise Unknown  # Blood saturates, and a binding that relies on it is worth a look
        return Value(Type(target), wrap(target, math.trunc(x)))

    def on_as(self, node, kind, want):
        """Blood has no `as`: this is what the cast would give."""
        found = self.attempt(node) or self.value(node, Type("i64"))
        if kind not in BITS or not isinstance(found.data, int):
            raise Unknown
        return Value(Type(kind), wrap(kind, int(found.data)))

    def on_unary(self, op, node, want):
        if op == "-" and node[0] == "number":  # -(128) fits in an i8
            return self.on_number(-node[1], node[2], want)
        found = self.value(node, want)
        kind, x = found.type.name, found.data
        if op == "!" and kind == "bool":
            return Value(BOOL, not x)
        if op == "~" and kind in BITS:
            return Value(found.type, wrap(kind, ~x))
        if op in "-+" and (kind in FLOATS or kind in BITS and wrap(kind, -x) == -x):
            return Value(found.type, -x if op == "-" else x)
        raise Unknown

    def binary(self, op, left, right, want):
        if op in ("&&", "||"):  # both sides have to be known, though Blood may skip one
            a, b = self.value(left, BOOL).data, self.value(right, BOOL).data
            return Value(BOOL, a and b if op == "&&" else a or b)
        if op in COMPARE:
            found = [self.attempt(left), self.attempt(right)]
            stated = next((v.type for v in found if v), Type("i64"))
            a, b = (v or self.value(node, stated) for v, node in zip(found, (left, right), strict=True))
            if op in ("==", "!=") and a.type == b.type and a.type.name in ("[]", "()"):
                return Value(BOOL, self.equal(a, b) == (op == "=="))
            kinds = {a.type.name, b.type.name}
            ordered = kinds <= {"u8", "u16", "u32", "u64"} or len(kinds) == 1 and kinds <= {*BITS, *FLOATS}
            if not ordered and not (op in ("==", "!=") and kinds in ({"bool"}, {"str"})):
                raise Unknown
            return Value(BOOL, COMPARE[op](a.data, b.data))
        if op in ("<<", ">>"):
            a = self.value(left, want)
            b = self.attempt(right) or self.value(right, a.type)
            kind, x, by = a.type.name, a.data, b.data
            narrower = b.type.name[0] == "u" == kind[0] and BITS[b.type.name] <= BITS[kind]
            if kind not in BITS or b.type != a.type and not narrower or not 0 <= by < BITS[kind]:
                raise Unknown
            return Value(a.type, wrap(kind, x << by) if op == "<<" else x >> by)
        a, b = self.same([left, right], want)
        kind, x, y = a.type.name, a.data, b.data
        if kind in FLOATS and op in "+-*/%":
            result = {"/": divide, "%": remainder}.get(op) or ARITHMETIC[op]
            return Value(a.type, fit(kind, result(x, y)))
        if kind not in BITS or op in "/%" and not y:
            raise Unknown
        if op in "/%":
            quotient = abs(x) // abs(y) * (-1 if (x < 0) != (y < 0) else 1)
            result = quotient if op == "/" else x - quotient * y
        else:
            quotient = result = ARITHMETIC[op](x, y)
        if wrap(kind, quotient) != quotient:
            raise Unknown  # Blood stops at an overflow
        return Value(a.type, result)

    def within(self, names: dict, node: tuple, want: Type | None) -> Value:
        before, self.locals = self.locals, names
        try:
            return self.value(node, want)
        finally:
            self.locals = before

    def on_block(self, lets, final, want):
        names = dict(self.locals)
        for name, kind, fields, node in lets:
            if kind and kind not in (*BITS, *FLOATS, "bool"):
                raise Unknown
            try:
                found = self.within(names, node, Type(kind) if kind else None)
            except Untyped:
                if fields is not None:
                    raise Unknown from None
                names[name] = node, dict(names)  # what uses it gives it a type
                continue
            if fields is None:
                names[name] = found
                continue
            if not name:
                if found.type.name != "()" or len(fields) != len(found.data):
                    raise Unknown
                names.update(zip(fields, found.data, strict=True))
                continue
            struct = self.scope.find(self.scope.structs, name)
            if not struct or struct[0] != found.type or not isinstance(found.data, dict):
                raise Unknown
            if sorted(fields) != sorted(found.data):
                raise Unknown
            names.update((f, found.data[f]) for f in fields)
        return self.within(names, final, want)

    def on_loop(self, value, want):
        return self.value(value, want)

    def on_if(self, test, then, other, want):
        return self.branch(*((then, other) if self.value(test, BOOL).data else (other, then)), want=want)

    def branch(self, taken: tuple, *others: tuple, want: Type | None, outside: dict | None = None) -> Value:
        """The other branches can state the type of the one that is taken."""
        if found := self.attempt(taken, want):
            return found
        saved, self.locals = self.locals, self.locals if outside is None else outside
        for node in others:
            try:
                want = self.value(node).type
            except Unknown:
                continue
            self.locals = saved
            return self.value(taken, want)
        raise Untyped

    def on_match(self, node, arms, want):
        subject, cases = self.value(node), []
        if subject.type.name in FLOATS:
            raise Unknown
        if subject.type.name == "()":
            return self.tuple_match(subject, arms, want)
        for patterns, result in arms:
            for pattern in patterns:
                payload_patterns, extra = (), {}
                if pattern[0] == "call":
                    names = dotted(pattern[1])
                    enum = self.scope.find(self.scope.enums, ".".join(names[:-1]))
                    payloads = self.scope.find(self.scope.enum_payloads, ".".join(names[:-1])) or {}
                    if not enum or enum[0] != subject.type or names[-1] not in payloads or payloads[names[-1]] is None:
                        raise Unknown
                    if len(pattern[2]) != len(payloads[names[-1]]):
                        raise Unknown
                    payload_patterns = tuple(zip(pattern[2], payloads[names[-1]], strict=True))
                    key = names[-1]
                elif pattern[0] == "struct_pattern":
                    kind, fields = self.scope.find(self.scope.structs, pattern[1]) or (None, {})
                    if kind != subject.type or sorted(fields) != sorted(pattern[2]):
                        raise Unknown
                    key, extra = None, {f: subject.data[f] for f in fields}
                else:
                    names, key = dotted(pattern), None
                    if names[:1] and names[0] in self.locals:
                        raise Unknown  # it binds a new name
                    if names != ["_"]:
                        if pattern[0] != "name" or self.named(names, missing=None):
                            key = self.value(pattern, subject.type).data
                        elif len(patterns) == 1 and patterns is arms[-1][0]:
                            extra = {names[0]: subject}
                        else:
                            raise Unknown
                if any(key == k and type(key) is type(k) for k, *_ in cases):
                    raise Unknown
                cases.append((key, result, payload_patterns, extra))
        keys = [k for k, *_ in cases]
        variants = next((e[1] for e in self.scope.enums.values() if e and e[0] == subject.type), {True, False})
        if None not in keys and not (subject.type.name not in (*BITS, "str") and variants <= {*keys}):
            raise Unknown
        subject_key = subject.data.name if isinstance(subject.data, Variant) else subject.data
        selected = next((case for case in cases if case[0] == subject_key or case[0] is None), None)
        if not selected:
            raise Unknown
        key, taken, payload_patterns, extra = selected
        bindings = dict(extra)
        if payload_patterns:
            if not isinstance(subject.data, Variant) or subject.data.name != key:
                raise Unknown
            for pattern, value in zip(payload_patterns, subject.data.payload, strict=True):
                node, _ = pattern
                names = dotted(node)
                if node[0] == "name" and names == ["_"]:
                    continue
                if node[0] == "name" and self.named(names, missing=None) is None:
                    if names[0] in self.locals or names[0] in bindings:
                        raise Unknown
                    bindings[names[0]] = value
                    continue
                if self.value(node, value.type) != value:
                    raise Unknown
        bound = {id(r) for _, r, p, e in cases if p or e}
        before, self.locals = self.locals, {**self.locals, **bindings}
        try:
            others = (r for _, r, *_ in cases if r is not taken and id(r) not in bound)
            return self.branch(taken, *others, want=want, outside=before)
        finally:
            self.locals = before

    def pattern(self, node, value, found) -> bool:
        """Whether a match pattern matches a value, with bindings."""
        if node[0] == "tuple":
            if value.type.name != "()" or len(node[1]) != len(value.data):
                raise Unknown
            return all([self.pattern(p, v, found) for p, v in zip(node[1], value.data, strict=True)])
        names = dotted(node)
        if names == ["_"]:
            return True
        if node[0] == "name" and self.named(names, missing=None) is None:
            if names[0] in self.locals or names[0] in found:
                raise Unknown
            found[names[0]] = value
            return True
        if node[0] not in ("number", "known", "name", "field"):
            raise Unknown
        return self.value(node, value.type) == value

    def tuple_match(self, subject, arms, want):
        cases, exhaustive = [], False
        for patterns, result in arms:
            for node in patterns:
                found = {}
                cases.append((self.pattern(node, subject, found), result, found))
                exhaustive |= dotted(node) == ["_"]
        selected = next((c for c in cases if c[0]), None)
        if not exhaustive or not selected:
            raise Unknown
        _, taken, bindings = selected
        before, self.locals = self.locals, {**self.locals, **bindings}
        try:
            return self.branch(taken, *(r for _, r in arms if r is not taken), want=want, outside=before)
        finally:
            self.locals = before


def evaluate(node: tuple, want: Type | None, scope: Scope) -> Value:
    """The value of a constant of type `want`, or of the type that its value states."""
    run = Evaluator(scope)
    if want and want.name in BITS and node[0] in COMPARE:  # a C flag, written as 1 or 0
        return Value(want, int(run.value(node, BOOL).data))
    if want and want.name in FLOATS and node[0] == "number" and not node[2]:
        node = ("number", float(node[1]), "")
    found = run.value(node, want)
    written = node[0] == "call" and dotted(node[1])[-1:] == ["from_bits"]
    if found.type.name in FLOATS and not run.finite and not written:
        raise Unknown  # an infinity or a NaN that is not written as such is seldom meant
    return found
