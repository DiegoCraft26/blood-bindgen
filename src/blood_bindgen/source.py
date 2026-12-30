"""Read the `extern service` and `struct` declarations of Blood files that we did not generate."""

import bisect
import collections
import contextlib
import itertools
import math
import re
import struct as struct_
import sys
from dataclasses import dataclass, field

TOKEN = re.compile(
    r"""(//[^\r\n]*)"""
    r"""|r(?P<pounds>\#*)"[\s\S]*?"(?P=pounds)|'(?:\\.[^'\n]*|[^'\\\n])'"""
    r"""|->|@?(?:r\#)?[A-Za-z_]\w*(?:\.(?:r\#)?[A-Za-z_]\w*)*|\d\w*|\S"""
)
# Names with a meaning of their own here: a struct of the file with one of them goes by its full name.
BUILTIN = re.compile(r"[iu](8|16|32|64)|f32|f64|bool|C(Long|Size|Ssize|Off|ULong|Str|Fn)|(Mut)?Ptr|Option|Ctx")


class Unreadable(Exception):
    at = (0, 0)  # (index of the file, line)


@dataclass(frozen=True)
class Type:
    name: str  # "[]" for a slice or array, "()", "fn", or the name without std.ffi.
    args: tuple = ()  # element, type arguments, or ((mode, type), ...) of a fn
    extra: object = None  # array length, or result of a fn


@dataclass
class Param:
    name: str
    mode: str  # "", "mut" or "move"
    flat: bool  # @ptr
    type: Type


@dataclass
class Function:
    name: str  # Service.function
    symbol: str
    params: list
    result: Type | None
    problem: str = ""
    by_attribute: bool = False  # the symbol is from `@c_symbol`: with `= "..."` Blood calls it
    fails: bool = False
    fixed: int | None = None  # how many parameters come before `...`
    at: tuple = ()  # (index of the file, line)


@dataclass
class Struct:
    name: str
    repr: str  # "C", "transparent" or ""
    fields: list
    problem: str = ""
    at: tuple = field(default=(), compare=False)  # the same struct in two files is still the same
    private: bool = False  # a field is `priv`, as in every handle that Blood passes by value in an Option


@dataclass
class Enum:
    name: str
    repr: str  # e.g. "i32", "u8", "C", or ""
    variants: list[tuple[str, int]]
    problem: str = ""
    at: tuple = field(default=(), compare=False)


@dataclass
class Constant:
    name: str
    type: str  # "" if Blood infers it
    value: int | float | str | bytes | None  # None if it is not a plain literal
    at: tuple


def lex(text: str, at: int = 0, depth: float = math.inf):
    """(start, end) of every token but comments, up to the `}` that ends `depth` blocks."""
    while depth and (m := TOKEN.search(text, at)):
        at = string_end(text, m.start()) if m[0] == '"' else m.end()
        depth += (m[0] == "{") - (m[0] == "}")
        if not m[1]:
            yield m.start(), at


def string_end(text: str, start: int) -> int:
    """The end of a string literal: a `${...}` in it holds code, which may hold more strings."""
    quote = '"""' if text.startswith('"""', start) else '"'
    stop = quote if text[start - 1 : start] == "b" else rf"{quote}|\$\{{"
    piece, at = re.compile(rf"(?:\\.|\$\$|(?!{stop})[^\\])*+({stop})", re.S), start + len(quote)
    while m := piece.match(text, at):
        at = m.end()
        if m[1] == quote:
            return at
        at = max((end for _, end in lex(text, at, 1)), default=at)
    return len(text)


class Tokens:
    def __init__(self, text: str, labels: dict | None = None, file: int = 0, space: str = ""):
        self.labels = labels or {}  # of the files read together
        self.space = space  # the namespace, with a dot in front
        found = list(lex(text))
        self.items = [text[start:end] for start, end in found]
        self.offsets = [start for start, _ in found]
        self.lines = [m.start() for m in re.finditer("\n", text)]
        self.file = file
        self.at = 0

    def place(self) -> tuple[int, int]:
        """The file and the line of the token just taken."""
        return self.file, bisect.bisect_left(self.lines, self.offsets[self.at - 1]) + 1

    def peek(self) -> str:
        return self.items[self.at] if self.at < len(self.items) else ""

    def take(self, expected: str | None = None) -> str:
        token = self.peek()
        if not token or expected not in (None, token):
            raise Unreadable(f"expected {expected or 'more'}, found {token or 'the end of the file'}")
        self.at += 1
        return token

    def accept(self, token: str) -> bool:
        if self.peek() != token:
            return False
        self.at += 1
        return True

    def block(self) -> list[str]:
        """The tokens up to the bracket that closes the one just taken, without a comma at the end."""
        start, depth = self.at, 1
        while depth:
            token = self.take()
            depth += (token in ("(", "[", "{")) - (token in (")", "]", "}"))
        return self.items[start : self.at - 1 - (self.items[self.at - 2] == ",")]

    def value(self):
        """Skip the default of a field, up to a comma, the end or the next field, which may only be on a new line."""
        while self.peek() not in (",", "}", "pub", "priv") and self.items[self.at + 1 : self.at + 2] != [":"]:
            if self.take() in ("(", "[", "{"):
                self.block()

    def arguments(self) -> list[tuple[str, Type]]:
        """(mode, type) of each, up to the closing parenthesis."""
        args = []
        while not self.accept(")"):
            args.append((self.take() if self.peek() in ("mut", "move") else "", self.type()))
            self.accept(",")
        return args

    def type(self) -> Type:
        token = self.take()
        if token == "[":
            element, length = self.type(), None
            if self.accept(";"):
                number = re.fullmatch(
                    r"(0[xX][\da-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|\d[\d_]*)(?:[iu](?:8|16|32|64))?",
                    self.peek(),
                )
                digits = number[1].replace("_", "") if number else ""
                base = {"0x": 16, "0o": 8, "0b": 2}.get(digits[:2].lower(), 10)
                body = digits[2:] if base != 10 else digits
                if not number or not body or len(body) > {2: 64, 8: 22, 10: 20, 16: 16}[base]:
                    raise Unreadable(f"array length {self.peek()}")
                length = int(body, base)
                self.take()
            self.take("]")
            return Type("[]", (element,), length)
        if token == "(":
            args = [a for _, a in self.arguments()]
            if self.accept("->"):  # a Blood closure, which crosses to C in its own way
                return Type("closure", tuple(args), self.type())
            if args:
                raise Unreadable("tuple")
            return Type("()")
        if token == "fn":
            self.take("(")
            args = self.arguments()
            return Type("fn", tuple(args), self.type() if self.accept("->") else None)
        if token.isdigit():  # a lane count, as in simd<f32, 4>
            return Type(token)
        if not re.fullmatch(r"(r#)?[A-Za-z_][\w.]*", token) or token in ("mut", "view", "move"):
            raise Unreadable(f"type starting with {token}")
        args = []
        if self.accept("<"):
            while not self.accept(">"):
                args.append(self.type())
                self.accept(",")
        name = token.replace("r#", "")
        near, far = f"{self.space}.{name}", f".{name}"  # Blood looks in the namespace, and then from the root
        if near in self.labels or far in self.labels:
            return Type(self.labels.get(near) or self.labels[far], tuple(args))
        name = name.removeprefix("std.ffi.")  # or a type of a file that was not given
        return Type(rootless(near) if name in self.labels else name, tuple(args))


def last(name: str) -> str:
    return name.rpartition(".")[2]


def rootless(full: str) -> str:
    """`a.Rect` for `.a.Rect`, but `.Rect` stays, so that it is no other `Rect`."""
    return full[1:] if "." in full[1:] else full


def labels(texts: list[str]) -> dict[str, str]:
    """`.a.Rect` -> `Rect`, or `a.Rect` if another namespace has a `Rect` too. Each result is a key as well."""
    found = {}
    for text in texts:
        space = ""
        for kind, name in itertools.pairwise(Tokens(text).items):
            if kind == "namespace":
                space = f".{name}".replace("r#", "")
            elif kind in ("struct", "enum", "type"):
                found[f"{space}.{name}".replace("r#", "")] = last(name.replace("r#", ""))
    count = collections.Counter(found.values())
    found = {f: rootless(f) if count[x] > 1 or BUILTIN.fullmatch(x) else x for f, x in found.items()}
    return found | {x: x for x in found.values()}


def quoted(token: str) -> str | None:
    """The text of a string literal, plain or raw, but not of a `\"""` block."""
    m = re.fullmatch(r'(?!""")(?:r(\#*))?"(.*)"(?(1)\1)', token, re.S)
    return m[2] if m else None


def function(t: Tokens, service: str, symbol: str) -> Function:
    name = t.take().removeprefix("r#")
    f = Function(f"{service}.{name}", symbol or name, [], None, by_attribute=bool(symbol))
    try:
        t.take("(")
        while not t.accept(")"):
            flat = False
            if t.accept("."):
                t.take("."), t.take(".")
                f.fixed = len(f.params)
            while t.peek().startswith("@"):
                flat |= t.take() == "@ptr"
            mode = t.take() if t.peek() in ("mut", "move") else ""
            parameter = t.take().removeprefix("r#")
            t.take(":")
            f.params.append(Param(parameter, mode, flat, t.type()))
            if not t.accept(","):
                t.take(")")
                break
        if t.accept("->"):
            f.result = t.type()
    except Unreadable as e:
        f.problem = f"could not read the declaration: {e}"
    # What follows: effects, then the symbol. It ends where the next declaration starts.
    while t.peek() not in ("", "fn", "pub", "priv", "}") and not t.peek().startswith("@"):
        token = t.take()
        f.fails |= token == "fails"
        if token == "=":
            f.symbol, f.by_attribute = quoted(t.take()) or "", False
        elif token in ("{", "(", "["):
            t.block()
    return f


INDIRECT = "@indirect calls a function pointer, not a symbol"


def off_system(inside: list[str]) -> bool:
    """Whether `@target(...)` leaves out the system whose C headers we read."""
    systems = [quoted(inside[i + 2]) for i, x in enumerate(inside[:-2]) if x == "os"]
    return bool(systems) and ("macos" if sys.platform == "darwin" else "linux") not in systems


def service(t: Tokens, name: str) -> list[Function]:
    found, symbol, off, problem = [], "", False, ""
    while not t.accept("}"):
        token = t.take()
        if token == "fn":
            at = t.place()
            f = function(t, name, symbol)
            f.at = at
            f.problem = problem or f.problem
            found += [] if off else [f]
            symbol, off, problem = "", False, ""
        elif token == "@indirect":
            problem = INDIRECT
        elif token.startswith("@") and t.accept("("):
            inside = t.block()
            if token.startswith("@objc"):
                problem = "Objective-C, which is not compared"
            if token == "@c_symbol":
                symbol = quoted(inside[0]) if len(inside) == 1 else None
                if symbol is None:
                    raise Unreadable("@c_symbol without a name in quotes")
                problem = "@c_symbol takes the address of the symbol, and does not call it"
            off |= token == "@target" and off_system(inside)
    return found


def struct(t: Tokens, name: str, layout: str) -> Struct:
    s = Struct(name, layout, [])
    if t.accept("<"):
        s.problem = "generic struct"
        while t.take() != ">":
            pass
    if not t.accept("{"):
        s.problem = "not a struct with named fields"
        return s
    body = Tokens("", t.labels, space=t.space)
    body.items = [*t.block(), "}"]
    try:
        while not body.accept("}"):
            while body.peek() in ("pub", "priv"):
                s.private |= body.take() == "priv"
            field = body.take().removeprefix("r#")
            body.take(":")
            s.fields.append((field, body.type()))
            if body.accept("="):
                body.value()
            body.accept(",")
    except Unreadable as e:
        s.problem = f"could not read the fields: {e}"
    return s


def enum(t: Tokens, name: str, layout: str) -> Enum:
    e = Enum(name, layout, [])
    if t.accept("<"):
        e.problem = "generic enum"
        while t.take() != ">":
            pass
    if not t.accept("{"):
        e.problem = "not an enum with variants"
        return e
    body = Tokens("", t.labels, space=t.space)
    body.items = [*t.block(), "}"]
    next_value = 0
    try:
        while not body.accept("}"):
            while body.peek().startswith("@"):
                body.take()
                if body.accept("("):
                    body.block()
            variant = body.take().removeprefix("r#")
            if body.peek() in ("(", "{"):
                e.problem = "enum has payload variants"
                return e
            if body.accept("="):
                expr = []
                while body.peek() not in (",", "}", ""):
                    tok = body.take()
                    expr.append(tok)
                    if tok in ("(", "[", "{"):
                        expr.extend(body.block())
                        expr.append({"(": ")", "[": "]", "{": "}"}[tok])
                val = literal(expr)
                if val is None or not isinstance(val, int) or "".join(expr) in ("true", "false"):
                    e.problem = f"variant {variant} has a non-literal discriminant"
                    return e
                value = val
            else:
                value = next_value
            e.variants.append((variant, value))
            next_value = value + 1
            body.accept(",")
    except Unreadable as exc:
        e.problem = f"could not read the variants: {exc}"
    return e


def read(texts: list[str]) -> tuple[list[Function], dict[str, Struct], dict[str, Enum]]:
    functions, structs, enums = [], {}, {}
    names = labels(texts)
    for i, text in enumerate(texts):
        t = Tokens(text, names, i)
        try:
            declarations(t, functions, structs, enums)
        except Unreadable as e:
            e.at = t.place()
            raise
    return functions, structs, enums


def declarations(t: Tokens, functions: list[Function], structs: dict[str, Struct], enums: dict[str, Enum]):
    layout, seen = "", set()  # the attributes of the declaration that follows them
    while t.peek():
        token = t.take()
        if token.startswith("@"):
            inside = t.block() if t.accept("(") else []
            if token == "@repr":  # "C , align ( 16 )" is not plain C
                layout = " ".join(inside).removesuffix(" , nopad")
            else:
                seen.add("off" if token == "@target" and off_system(inside) else token)
            continue
        if token in ("pub", "priv", "linear", "shareable"):
            if t.accept("("):
                t.block()
            continue
        if token == "namespace":
            t.space = f".{t.take()}".replace("r#", "")
        elif token == "extern" and t.accept("service"):
            name = t.take()
            if t.accept("default"):  # its layer
                t.take()
            t.take("{")
            found = service(t, name)
            for f in found:
                f.problem = INDIRECT if "@indirect" in seen else f.problem
            functions += [] if "off" in seen else found
        elif token == "struct" and re.fullmatch(r"[A-Za-z_r][\w.#]*", t.peek()):
            at = t.place()
            name = f"{t.space}.{t.take()}".replace("r#", "")
            s = struct(t, t.labels.get(name, name), layout)
            s.at = at
            if "@align" in seen:
                s.problem = "@align changes its layout"
            if "off" not in seen:
                if structs.get(s.name, s) != s:
                    s.problem = "declared more than once, with differences"
                structs[s.name] = s
        elif token == "enum" and re.fullmatch(r"[A-Za-z_r][\w.#]*", t.peek()):
            at = t.place()
            name = f"{t.space}.{t.take()}".replace("r#", "")
            e = enum(t, t.labels.get(name, name), layout)
            e.at = at
            if "off" not in seen:
                if enums.get(e.name, e) != e:
                    e.problem = "declared more than once, with differences"
                enums[e.name] = e
        layout, seen = "", set()


NUMBER = re.compile(
    r"([-+]?)(0x[\da-f_]+(\.[\da-f_]*)?p[-+]?\d+|0x[\da-f_]+|0o[0-7_]+|0b[01_]+|\d[\d_]*(\.\d[\d_]*)?(e[-+]?\d[\d_]*)?)"
    r"(?:[iu](?:8|16|32|64|size)|f32|f64)?",
    re.I,
)


ESCAPE = re.compile(r"\\x([\da-f]{2})|\\u\{([\da-f]+)\}|\\(.)|\$(.)", re.I | re.S)
PLAIN = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", '"': '"', "\\": "\\", "'": "'"}


_INT_TYPES: dict[str, tuple[int, bool]] = {
    "i8": (8, True),
    "u8": (8, False),
    "i16": (16, True),
    "u16": (16, False),
    "i32": (32, True),
    "u32": (32, False),
    "i64": (64, True),
    "u64": (64, False),
    "isize": (struct_.calcsize("n") * 8, True),
    "usize": (struct_.calcsize("N") * 8, False),
}

_INT_TOKEN = re.compile(
    r"\s*(<<|>>|[|&^+\-*/%~()]|\.\s*[A-Za-z_]\w*|\b(?:as|true|false)\b|\b(?:[iu](?:8|16|32|64|size))\b"
    r"|(?:0[xX][\da-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|\d[\d_]*)(?:([iu])(8|16|32|64|size))?)"
)


def _wrap_int(val: int, bits: int, signed: bool) -> int:
    wrapped = val & ((1 << bits) - 1)
    if signed and wrapped >= (1 << (bits - 1)):
        wrapped -= 1 << bits
    return wrapped


def _merge_int_type(lhs: str | None, rhs: str | None) -> str | None:
    if lhs is None:
        return rhs
    if rhs is None or lhs == rhs:
        return lhs
    raise ValueError  # conflicting suffixes must not look like an untyped method argument


def _eval_bit_method(val: int, ty: str | None, method: str, count: int | None = None) -> int:
    if ty is None:
        raise ValueError  # untyped receiver has no bit width
    bits, signed = _INT_TYPES[ty]
    lo = -(1 << (bits - 1)) if signed else 0
    hi = (1 << (bits - 1)) if signed else (1 << bits)
    if not (lo <= val < hi):
        raise ValueError  # value out of range for receiver type
    masked = val & ((1 << bits) - 1)
    if method == "leading_zeros":
        return bits - masked.bit_length()
    if method == "trailing_zeros":
        return (masked & -masked).bit_length() - 1 if masked else bits
    if method == "popcount":
        if signed:
            raise ValueError  # Blood only defines .popcount() on unsigned integers
        return masked.bit_count()
    if method == "swap_bytes":
        result = int.from_bytes(masked.to_bytes(bits // 8, "little"), "big")
    elif method == "reverse_bits":
        result = int(f"{masked:0{bits}b}"[::-1], 2)
    else:
        if count is None or not 0 <= count < hi:
            raise ValueError
        shift = (count if method == "rotate_left" else -count) % bits
        result = (masked << shift) | (masked >> (bits - shift))
    return _wrap_int(result, bits, signed)


def _eval_int_expr_typed(text: str) -> tuple[int, str | None] | None:
    """Safely evaluate constant integer expressions with operators, `as` casts, and typed integer methods."""
    pos, n = 0, len(text)
    toks: list[tuple[str, int | str | None, str | None]] = []
    while pos < n:
        if text[pos:].isspace():
            break
        m = _INT_TOKEN.match(text, pos)
        if not m:
            return None
        raw = m.group(1)
        pos = m.end()
        if raw in ("<<", ">>", "|", "&", "^", "+", "-", "*", "/", "%", "~", "(", ")", "as"):
            toks.append((raw, None, None))
        elif raw.startswith("."):
            toks.append(("METHOD", raw[1:].lstrip(), None))
        elif raw in ("true", "false"):
            toks.append(("BOOL", int(raw == "true"), None))
        elif raw in _INT_TYPES:
            toks.append(("TYPE", raw, None))
        else:
            signed_ch, width_s = m.group(2), m.group(3)
            digits = re.sub(r"[iu](?:8|16|32|64|size)$", "", raw, flags=re.I).replace("_", "")
            base = {"0x": 16, "0o": 8, "0b": 2}.get(digits[:2].lower(), 10)
            try:
                val = int(digits, base)
            except ValueError:
                return None
            int_type = f"{signed_ch.lower()}{width_s}" if signed_ch and width_s else None
            toks.append(("NUM", val, int_type))
    if not toks:
        return None
    idx = 0

    def peek() -> str | None:
        return toks[idx][0] if idx < len(toks) else None

    def parse_or() -> tuple[int, str | None]:
        val, ty = parse_xor()
        while peek() == "|":
            nonlocal idx
            idx += 1
            rv, rty = parse_xor()
            val, ty = val | rv, _merge_int_type(ty, rty)
        return val, ty

    def parse_xor() -> tuple[int, str | None]:
        val, ty = parse_and()
        while peek() == "^":
            nonlocal idx
            idx += 1
            rv, rty = parse_and()
            val, ty = val ^ rv, _merge_int_type(ty, rty)
        return val, ty

    def parse_and() -> tuple[int, str | None]:
        val, ty = parse_shift()
        while peek() == "&":
            nonlocal idx
            idx += 1
            rv, rty = parse_shift()
            val, ty = val & rv, _merge_int_type(ty, rty)
        return val, ty

    def parse_shift() -> tuple[int, str | None]:
        val, ty = parse_add()
        while peek() in ("<<", ">>"):
            nonlocal idx
            op = toks[idx][0]
            idx += 1
            rv, _ = parse_add()
            if not (0 <= rv < 64):
                raise ValueError  # shift out of range
            val = (val << rv) if op == "<<" else (val >> rv)
        return val, ty

    def parse_add() -> tuple[int, str | None]:
        val, ty = parse_mul()
        while peek() in ("+", "-"):
            nonlocal idx
            op = toks[idx][0]
            idx += 1
            rv, rty = parse_mul()
            val = (val + rv) if op == "+" else (val - rv)
            ty = _merge_int_type(ty, rty)
        return val, ty

    def parse_mul() -> tuple[int, str | None]:
        val, ty = parse_cast()
        while peek() in ("*", "/", "%"):
            nonlocal idx
            op = toks[idx][0]
            idx += 1
            rv, rty = parse_cast()
            if op == "*":
                val = val * rv
            else:
                if rv == 0:
                    raise ValueError  # division by zero
                q = abs(val) // abs(rv)
                if (val < 0) ^ (rv < 0):
                    q = -q
                val = q if op == "/" else val - q * rv
            ty = _merge_int_type(ty, rty)
        return val, ty

    def parse_cast() -> tuple[int, str | None]:
        nonlocal idx
        if peek() == "BOOL":
            val: int = toks[idx][1]  # type: ignore[assignment]
            ty: str | None = None
            idx += 1
            if peek() != "as":
                raise ValueError  # bool requires `as <int>`
        else:
            val, ty = parse_unary()
        while peek() == "as":
            idx += 1
            if peek() != "TYPE":
                raise ValueError  # expected integer type after `as`
            target_ty: str = toks[idx][1]  # type: ignore[assignment]
            bits, signed = _INT_TYPES[target_ty]
            idx += 1
            val = _wrap_int(val, bits, signed)
            ty = target_ty
        return val, ty

    def parse_unary() -> tuple[int, str | None]:
        nonlocal idx
        if peek() == "~":
            idx += 1
            val, ty = parse_unary()
            if ty is not None:
                bits, signed = _INT_TYPES[ty]
                if not signed:
                    return (~val) & ((1 << bits) - 1), ty
            return ~val, ty
        if peek() == "-":
            idx += 1
            val, ty = parse_unary()
            return -val, ty
        if peek() == "+":
            idx += 1
            return parse_unary()
        return parse_postfix()

    def parse_postfix() -> tuple[int, str | None]:
        nonlocal idx
        val, ty = parse_primary()
        while peek() == "METHOD":
            method: str = toks[idx][1]  # type: ignore[assignment]
            idx += 1
            if peek() != "(":
                raise ValueError  # expected `(` after method name
            idx += 1
            if method == "abs":
                if peek() != ")":
                    raise ValueError  # abs() takes no arguments
                idx += 1
                if ty is None:
                    raise ValueError
                bits, signed = _INT_TYPES[ty]
                if not signed:
                    raise ValueError
                lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
                if not (lo < val <= hi):
                    raise ValueError
                val = abs(val)
            elif method in ("leading_zeros", "trailing_zeros", "popcount", "swap_bytes", "reverse_bits"):
                if peek() != ")":
                    raise ValueError
                idx += 1
                val = _eval_bit_method(val, ty, method)
                if method in ("leading_zeros", "trailing_zeros"):
                    ty = "u32"
            elif method in ("rotate_left", "rotate_right"):
                count, count_ty = parse_or()
                if peek() != ")" or (count_ty is not None and count_ty != ty):
                    raise ValueError
                idx += 1
                val = _eval_bit_method(val, ty, method, count)
            elif method.startswith("to_") and method[3:] in _INT_TYPES:
                if peek() != ")":
                    raise ValueError  # to_<int>() takes no arguments
                idx += 1
                target_ty = method[3:]
                bits, signed = _INT_TYPES[target_ty]
                val = _wrap_int(val, bits, signed)
                ty = target_ty
            elif method == "wrapping_neg":
                if peek() != ")":
                    raise ValueError  # wrapping_neg() takes no arguments
                idx += 1
                if ty is None:
                    raise ValueError
                bits, signed = _INT_TYPES[ty]
                lo = -(1 << (bits - 1)) if signed else 0
                hi = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
                if not (lo <= val <= hi):
                    raise ValueError
                val = _wrap_int(-val, bits, signed)
            elif method in (
                "wrapping_add",
                "wrapping_sub",
                "wrapping_mul",
                "saturating_add",
                "saturating_sub",
                "saturating_mul",
            ):
                arg_val, arg_ty = parse_or()
                if peek() != ")":
                    raise ValueError  # expected `)` after method argument
                idx += 1
                if ty is None or (arg_ty is not None and arg_ty != ty):
                    raise ValueError
                bits, signed = _INT_TYPES[ty]
                lo = -(1 << (bits - 1)) if signed else 0
                hi = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
                if not (lo <= val <= hi) or not (lo <= arg_val <= hi):
                    raise ValueError
                if method == "wrapping_add":
                    val = _wrap_int(val + arg_val, bits, signed)
                elif method == "wrapping_sub":
                    val = _wrap_int(val - arg_val, bits, signed)
                elif method == "wrapping_mul":
                    val = _wrap_int(val * arg_val, bits, signed)
                elif method == "saturating_add":
                    val = max(lo, min(hi, val + arg_val))
                elif method == "saturating_sub":
                    val = max(lo, min(hi, val - arg_val))
                else:
                    val = max(lo, min(hi, val * arg_val))
            else:
                raise ValueError  # unsupported method
        return val, ty

    def parse_primary() -> tuple[int, str | None]:
        nonlocal idx
        t = peek()
        if t == "NUM":
            _, val, ty = toks[idx]
            idx += 1
            return val, ty  # type: ignore[return-value]
        if t == "(":
            idx += 1
            val, ty = parse_or()
            if peek() != ")":
                raise ValueError  # unclosed parenthesis
            idx += 1
            return val, ty
        raise ValueError  # unexpected token

    try:
        result, result_ty = parse_or()
    except ValueError:
        return None
    return (result, result_ty) if idx == len(toks) else None


def _eval_int_expr(text: str) -> int | None:
    res = _eval_int_expr_typed(text)
    return res[0] if res is not None else None


def _parse_number(tokens: list[str]) -> int | float | None:
    sign, lo, hi = 1, 0, len(tokens)
    while lo < hi:
        if tokens[lo] in ("+", "-"):
            if tokens[lo] == "-":
                sign = -sign
            lo += 1
        elif tokens[lo] == "(" and tokens[hi - 1] == ")":
            depth = 0
            for i in range(lo, hi - 1):
                depth += (tokens[i] == "(") - (tokens[i] == ")")
                if depth <= 0:
                    return None
            if depth != 1:
                return None
            lo += 1
            hi -= 1
        else:
            break
    if lo >= hi or not (number := NUMBER.fullmatch("".join(tokens[lo:hi]))):
        return None
    digits = number[2].replace("_", "")
    if digits.lower().startswith("0x") and "p" in digits.lower():
        return sign * float.fromhex(digits)
    base = {"0x": 16, "0o": 8, "0b": 2}.get(digits[:2].lower(), 10)  # `010` is ten
    decimal = base == 10 and (number[4] or number[5])
    return sign * (float(digits) if decimal else int(digits, base))


def _split_top_level_cmp(text: str) -> tuple[str, str, str] | None:
    """Split a comparison expression on its single top-level operator, if any."""
    depth, i, n = 0, 0, len(text)
    found: tuple[int, int, str] | None = None
    while i < n:
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0:
            op = None
            if text.startswith(("==", "!=", "<=", ">="), i):
                op = text[i : i + 2]
            elif ch in "<>" and not text.startswith(("<<", ">>"), i):
                op = ch
            if op is not None:
                if found is not None:
                    return None
                found = (i, i + len(op), op)
                i += len(op)
                continue
        i += 1
    if found is None or depth != 0:
        return None
    lo, hi, op = found
    lhs, rhs = text[:lo].strip(), text[hi:].strip()
    if not lhs or not rhs:
        return None
    return lhs, op, rhs


_FLOAT_DOT_WS = re.compile(r"(?<=\w)\s*\.\s*(?=\w)")
_FLOAT_EXP_WS = re.compile(
    r"(\b(?:0[xX][\da-fA-F_]+(?:\.[\da-fA-F_]*)?[pP]|\d[\d_]*(?:\.\d[\d_]*)?[eE]))\s*([+-])\s*(\d)"
)
_INT_SUFFIX = re.compile(r"[iu](?:8|16|32|64|size)$", re.I)


def _normalize_float_expr(text: str) -> str:
    """Collapse spaces introduced by token joining inside float literals."""
    return _FLOAT_EXP_WS.sub(r"\1\2\3", _FLOAT_DOT_WS.sub(".", text))


def _eval_bool_expr(text: str) -> int | None:
    """Evaluate logical operators, boolean equality, and integer or typed float comparisons in constant expressions."""
    text = text.strip()
    if not text:
        return None

    def eval_cmp(segment: str) -> bool:
        parts = _split_top_level_cmp(segment)
        if parts is None:
            raise ValueError
        lhs_s, op, rhs_s = parts
        lhs: int | float | None = _eval_int_expr(lhs_s)
        rhs: int | float | None = _eval_int_expr(rhs_s)
        if lhs is None and rhs is None:
            lhs_f = _eval_float_expr_typed(_normalize_float_expr(lhs_s))
            rhs_f = _eval_float_expr_typed(_normalize_float_expr(rhs_s))
            if lhs_f is not None or rhs_f is not None:
                if lhs_f is None or rhs_f is None or lhs_f[1] is None or lhs_f[1] != rhs_f[1]:
                    raise ValueError
                lhs, rhs = lhs_f[0], rhs_f[0]
            elif op in ("==", "!="):
                lhs, rhs = parse_unary(lhs_s), parse_unary(rhs_s)
        if lhs is None or rhs is None:
            raise ValueError
        if op == "==":
            return lhs == rhs
        if op == "!=":
            return lhs != rhs
        if op == "<":
            return lhs < rhs
        if op == "<=":
            return lhs <= rhs
        if op == ">":
            return lhs > rhs
        return lhs >= rhs

    def split_logical(expr: str, target: str) -> list[str]:
        parts: list[str] = []
        depth, start, i, n = 0, 0, 0, len(expr)
        while i < n:
            ch = expr[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    raise ValueError
            elif depth == 0 and expr.startswith(target, i):
                parts.append(expr[start:i].strip())
                i += len(target)
                start = i
                continue
            i += 1
        if depth != 0:
            raise ValueError
        parts.append(expr[start:].strip())
        return parts

    # Parse every operand before any/all so short-circuiting cannot hide an unsupported expression.
    def parse_or(expr: str) -> bool:
        parts = split_logical(expr, "||")
        if any(not p for p in parts):
            raise ValueError
        return any([parse_and(p) for p in parts])

    def parse_and(expr: str) -> bool:
        parts = split_logical(expr, "&&")
        if any(not p for p in parts):
            raise ValueError
        return all([parse_unary(p) for p in parts])

    def parse_unary(expr: str) -> bool:
        expr = expr.strip()
        if not expr:
            raise ValueError
        if expr.startswith("!") and not expr.startswith("!="):
            return not parse_unary(expr[1:])
        if expr == "true":
            return True
        if expr == "false":
            return False
        if expr.startswith("(") and expr.endswith(")"):
            depth = 0
            wraps_all = True
            for ch in expr[:-1]:
                depth += (ch == "(") - (ch == ")")
                if depth == 0:
                    wraps_all = False
                    break
            if wraps_all:
                return parse_or(expr[1:-1])
        if m := re.fullmatch(r"(.+?)\s*\.\s*(is_finite|is_infinite|is_nan)\s*\(\s*\)", expr):
            recv = _eval_float_expr_typed(_normalize_float_expr(m[1]), allow_nonfinite=True)
            if recv is not None:
                val = recv[0]
                if m[2] == "is_finite":
                    return math.isfinite(val)
                if m[2] == "is_infinite":
                    return math.isinf(val)
                return math.isnan(val)
        return eval_cmp(expr)

    try:
        return int(parse_or(text))
    except ValueError:
        return None


def _eval_float_expr_typed(text: str, *, allow_nonfinite: bool = False) -> tuple[float, str | None] | None:
    """Safely evaluate float arithmetic, const methods (abs/floor/ceil/round/trunc/sqrt/min/max), and suffix."""
    pos, n = 0, len(text)
    toks: list[tuple[str, float | str | None]] = []
    saw_float = False
    expr_suffix: str | None = None
    while pos < n:
        ch = text[pos]
        if ch.isspace():
            pos += 1
            continue
        if ch in "+-*/%()":
            toks.append((ch, None))
            pos += 1
            continue
        if ch == ".":
            m = re.match(
                r"\.(abs|floor|ceil|round|trunc|sqrt|cbrt|exp|exp2|ln|log2|log10|min|max|hypot)\s*\(", text[pos:]
            )
            if m is None:
                return None
            toks.append(("METHOD", m[1]))
            pos += m.end()
            continue
        if m := NUMBER.match(text, pos):
            raw = m.group(0)
            if _INT_SUFFIX.search(raw):
                return None
            raw_lower = raw.lower()
            lit_suffix = "f32" if raw_lower.endswith("f32") else "f64" if raw_lower.endswith("f64") else None
            if lit_suffix is not None:
                if expr_suffix is not None and expr_suffix != lit_suffix:
                    return None
                expr_suffix = lit_suffix
            digits = m[2].replace("_", "")
            is_hex_float = digits.lower().startswith("0x") and "p" in digits.lower()
            is_dec_float = digits[:2].lower() not in ("0x", "0o", "0b") and bool(m[4] or m[5])
            if not (is_hex_float or is_dec_float):
                return None
            saw_float = True
            sign = -1.0 if m[1] == "-" else 1.0
            val = sign * (float.fromhex(digits) if is_hex_float else float(digits))
            toks.append(("FLOAT", val))
            pos = m.end()
            continue
        return None
    if not toks or not saw_float:
        return None

    idx = 0

    def narrow(val: float) -> float:
        if expr_suffix == "f32":
            if allow_nonfinite and not math.isfinite(val):
                return val
            try:
                val = struct_.unpack("<f", struct_.pack("<f", val))[0]
            except OverflowError:
                if allow_nonfinite:
                    return math.copysign(math.inf, val)
                raise ValueError from None
            except struct_.error:
                raise ValueError from None
        if not allow_nonfinite and not math.isfinite(val):
            raise ValueError
        return val

    def peek() -> str | None:
        return toks[idx][0] if idx < len(toks) else None

    def parse_add() -> float:
        nonlocal idx
        val = parse_mul()
        while peek() in ("+", "-"):
            op = toks[idx][0]
            idx += 1
            rhs = parse_mul()
            val = narrow(val + rhs if op == "+" else val - rhs)
        return val

    def parse_mul() -> float:
        nonlocal idx
        val = parse_unary()
        while peek() in ("*", "/", "%"):
            op = toks[idx][0]
            idx += 1
            rhs = parse_unary()
            if op in ("/", "%"):
                if rhs == 0.0:
                    if not allow_nonfinite:
                        raise ValueError
                    if op == "%" or math.isnan(val) or val == 0.0:
                        val = math.nan
                    else:
                        sign = 1.0 if math.copysign(1.0, rhs) > 0 else -1.0
                        val = math.copysign(math.inf, val) * sign
                elif allow_nonfinite and op == "%" and (math.isnan(val) or math.isnan(rhs) or math.isinf(val)):
                    val = math.nan
                else:
                    val = narrow(val / rhs if op == "/" else math.fmod(val, rhs))
            else:
                val = narrow(val * rhs)
        return val

    def parse_unary() -> float:
        nonlocal idx
        t = peek()
        if t == "-":
            idx += 1
            return -parse_unary()
        if t == "+":
            idx += 1
            return parse_unary()
        if t == "FLOAT":
            val = toks[idx][1]
            idx += 1
            return parse_methods(narrow(val))  # type: ignore[arg-type]
        if t == "(":
            idx += 1
            val = parse_add()
            if peek() != ")":
                raise ValueError
            idx += 1
            return parse_methods(val)
        raise ValueError

    def round_half_away(val: float) -> float:
        if not math.isfinite(val):
            return val
        mag = abs(val)
        whole = math.trunc(mag)
        return math.copysign(float(whole + (1 if mag - whole >= 0.5 else 0)), val)

    def cbrt_exact(val: float) -> float:
        res = math.cbrt(val)
        if math.isfinite(res):
            rounded = float(round(res))
            if rounded * rounded * rounded == val and math.isclose(res, rounded, rel_tol=1e-15, abs_tol=0.0):
                return math.copysign(abs(rounded), val)
        return res

    def parse_methods(val: float) -> float:
        # Postfix binds tighter than unary minus: -1.5f64.abs() is -(1.5f64.abs()).
        nonlocal idx
        while peek() == "METHOD":
            name = toks[idx][1]
            idx += 1
            if name in ("min", "max", "hypot"):
                rhs = parse_add()
                if peek() != ")":
                    raise ValueError
                idx += 1
                if name == "hypot":
                    val = narrow(math.hypot(val, rhs))
                else:
                    val = narrow(min(val, rhs) if name == "min" else max(val, rhs))
            else:
                if peek() != ")":
                    raise ValueError
                idx += 1
                if name == "sqrt":
                    if val < 0.0:
                        if allow_nonfinite:
                            val = math.nan
                            continue
                        raise ValueError
                    val = narrow(math.sqrt(val))
                elif not math.isfinite(val) and allow_nonfinite:
                    val = abs(val) if name == "abs" else val
                elif name in ("ln", "log2", "log10"):
                    if val <= 0.0:
                        if allow_nonfinite:
                            val = -math.inf if val == 0.0 else math.nan
                            continue
                        raise ValueError
                    log_fn = {"ln": math.log, "log2": math.log2, "log10": math.log10}[name]
                    val = narrow(log_fn(val))
                elif name in ("exp", "exp2"):
                    exp_fn = math.exp if name == "exp" else math.exp2
                    try:
                        val = narrow(exp_fn(val))
                    except OverflowError:
                        if allow_nonfinite:
                            val = math.inf
                            continue
                        raise ValueError from None
                else:
                    fn = {
                        "abs": abs,
                        "floor": math.floor,
                        "ceil": math.ceil,
                        "round": round_half_away,
                        "trunc": math.trunc,
                        "cbrt": cbrt_exact,
                    }[name]  # type: ignore[index]
                    val = narrow(float(fn(val)))
        return val

    try:
        result = parse_add()
    except ValueError:
        return None
    return (result, expr_suffix) if idx == len(toks) else None


def _eval_float_expr(text: str) -> float | None:
    """Safely evaluate floating-point arithmetic const expressions (`+`, `-`, `*`, `/`, parens)."""
    res = _eval_float_expr_typed(text)
    return res[0] if res is not None else None


def _join_expr_tokens(tokens: list[str]) -> str:
    return (
        " ".join(tokens)
        .replace("< <", "<<")
        .replace("> >", ">>")
        .replace("= =", "==")
        .replace("! =", "!=")
        .replace("< =", "<=")
        .replace("> =", ">=")
        .replace("& &", "&&")
        .replace("| |", "||")
    )


def _match_brace_block(tokens: list[str], start: int) -> int | None:
    """Return the index of the matching `}` for `tokens[start] == '{'`, or None."""
    if start >= len(tokens) or tokens[start] != "{":
        return None
    depth = 0
    for idx in range(start, len(tokens)):
        if tokens[idx] == "{":
            depth += 1
        elif tokens[idx] == "}":
            depth -= 1
            if depth == 0:
                return idx
    return None


def _parse_if_expr(tokens: list[str]) -> tuple[list[str], list[str], list[str]] | None:
    """Parse a top-level `if <cond> { <then> } else { <else> }` (or `else if ...`) token list."""
    if not tokens or tokens[0] != "if":
        return None
    depth = 0
    then_open: int | None = None
    for idx in range(1, len(tokens)):
        tok = tokens[idx]
        if tok in ("(", "["):
            depth += 1
        elif tok in (")", "]"):
            depth -= 1
            if depth < 0:
                return None
        elif tok == "{" and depth == 0:
            then_open = idx
            break
    if then_open is None or depth != 0:
        return None
    cond_tokens = tokens[1:then_open]
    if not cond_tokens:
        return None
    then_close = _match_brace_block(tokens, then_open)
    if then_close is None:
        return None
    then_tokens = tokens[then_open + 1 : then_close]
    if not then_tokens:
        return None
    else_idx = then_close + 1
    if else_idx >= len(tokens) or tokens[else_idx] != "else":
        return None
    after_else = else_idx + 1
    if after_else >= len(tokens):
        return None
    if tokens[after_else] == "{":
        else_close = _match_brace_block(tokens, after_else)
        if else_close is None or else_close != len(tokens) - 1:
            return None
        else_tokens = tokens[after_else + 1 : else_close]
        if not else_tokens:
            return None
        return cond_tokens, then_tokens, else_tokens
    if tokens[after_else] == "if":
        else_tokens = tokens[after_else:]
        if _parse_if_expr(else_tokens) is None:
            return None
        return cond_tokens, then_tokens, else_tokens
    return None


def _eval_if_expr(tokens: list[str]) -> int | float | str | None:
    """Evaluate a top-level constant `if <cond> { <then> } else { <else> }` expression."""
    parsed = _parse_if_expr(tokens)
    if parsed is None:
        return None
    cond_tokens, then_tokens, else_tokens = parsed
    cond = _eval_bool_expr(_join_expr_tokens(cond_tokens))
    if cond is None:
        return None
    return literal(then_tokens if cond else else_tokens)


def _decode_byte_string(inside: str) -> bytes | None:
    """Decode a Blood byte-string literal body (`b"..."`) into bytes, or None on unsupported escapes/non-ASCII."""
    out = bytearray()
    pos = 0
    simple = {"n": 10, "r": 13, "t": 9, "\\": 92, '"': 34, "'": 39, "0": 0}
    while pos < len(inside):
        ch = inside[pos]
        if ch == "\\":
            if pos + 1 >= len(inside):
                return None
            esc = inside[pos + 1]
            if esc in simple:
                out.append(simple[esc])
                pos += 2
            elif esc == "x" and pos + 4 <= len(inside):
                try:
                    out.append(int(inside[pos + 2 : pos + 4], 16))
                except ValueError:
                    return None
                pos += 4
            else:
                return None
        else:
            code = ord(ch)
            if code > 127:
                return None
            out.append(code)
            pos += 1
    return bytes(out)


def _eval_to_float(tokens: list[str]) -> float | None:
    """Evaluate `<expr>.to_f32()` / `<expr>.to_f64()` for supported numeric constant receivers."""
    if len(tokens) < 5 or tokens[-4] != "." or tokens[-3] not in ("to_f32", "to_f64"):
        return None
    if tokens[-2] != "(" or tokens[-1] != ")":
        return None
    target_ty = tokens[-3][3:]
    recv_tokens = tokens[:-4]
    if not recv_tokens:
        return None
    recv_expr = _join_expr_tokens(recv_tokens)
    recv_val: int | float | None = _eval_int_expr(recv_expr)
    if recv_val is None:
        recv_val = _eval_float_expr("".join(recv_tokens))
    if recv_val is None:
        return None
    try:
        val = float(recv_val)
        if target_ty == "f32":
            val = struct_.unpack("<f", struct_.pack("<f", val))[0]
    except (struct_.error, ValueError, OverflowError):
        return None
    return val if math.isfinite(val) else None


def _eval_float_to_bits(tokens: list[str]) -> tuple[int, str] | None:
    """Evaluate `<float-expr>.to_bits()` returning `(bits, target_int_type)` for typed `f32`/`f64` receivers."""
    if len(tokens) < 5 or tokens[-4] != "." or tokens[-3] != "to_bits":
        return None
    if tokens[-2] != "(" or tokens[-1] != ")":
        return None
    recv_tokens = tokens[:-4]
    if not recv_tokens:
        return None
    recv = _eval_float_expr_typed("".join(recv_tokens))
    if recv is None or recv[1] not in ("f32", "f64"):
        return None
    val, suffix = recv
    try:
        if suffix == "f32":
            return struct_.unpack("<I", struct_.pack("<f", val))[0], "u32"
        return struct_.unpack("<Q", struct_.pack("<d", val))[0], "u64"
    except (struct_.error, OverflowError):
        return None


def literal(tokens: list[str]) -> int | float | str | bytes | None:
    if tokens and tokens[0] == "if":
        return _eval_if_expr(tokens)
    if (to_float := _eval_to_float(tokens)) is not None:
        return to_float
    if (to_bits := _eval_float_to_bits(tokens)) is not None:
        return to_bits[0]
    if (
        len(tokens) == 2
        and tokens[0] == "b"
        and not tokens[1].startswith("r")
        and (inside := quoted(tokens[1])) is not None
    ):
        return _decode_byte_string(inside)
    text = "".join(tokens)
    if text in ("true", "false"):
        return int(text == "true")
    expr_text = _join_expr_tokens(tokens)
    if (bool_val := _eval_bool_expr(expr_text)) is not None:
        return bool_val
    if (value := _parse_number(tokens)) is not None:
        return value
    if (expr_val := _eval_int_expr(expr_text)) is not None:
        return expr_val
    if (float_val := _eval_float_expr(text)) is not None:
        return float_val
    if bits := re.fullmatch(
        r"std\.f(32|64)\.from_bits\((?:"
        r"(0[xX][0-9a-fA-F](?:[0-9a-fA-F_]*[0-9a-fA-F])?)|([0-9](?:[0-9_]*[0-9])?)"
        r")(?:u\1)?\)",
        text,
    ):
        size = int(bits[1]) // 8
        digits = (bits[2] or bits[3]).replace("_", "")
        try:
            value = int(digits, 16 if bits[2] else 10)
            data = value.to_bytes(size, "little")
        except (ValueError, OverflowError):
            return None
        return struct_.unpack({4: "<f", 8: "<d"}[size], data)[0]
    if len(tokens) != 1 or (inside := quoted(text)) is None or text.startswith("r"):
        return inside if len(tokens) == 1 else None
    escapes = list(ESCAPE.finditer(inside))
    if any(m[3] and m[3] not in PLAIN or m[4] and m[4] != "$" for m in escapes):  # `${...}` is an expression
        return None
    return ESCAPE.sub(lambda m: chr(int(m[1] or m[2], 16)) if m[1] or m[2] else PLAIN[m[3]] if m[3] else "$", inside)


INTS_AND_FLOATS = ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "isize", "usize", "f32", "f64")
FORMATS = dict(zip(INTS_AND_FLOATS, "bBhHiIqQnNfd", strict=True))


def typed(tokens: list[str], kind: str) -> int | float | str | bytes | None:
    """The literal as its type holds it: an f32 is rounded, and None is a number out of range or of another type."""
    if kind in _INT_TYPES and tokens and tokens[0] != "if":
        if (to_bits := _eval_float_to_bits(tokens)) is not None and to_bits[1] != kind:
            return None
        if (
            (typed_int := _eval_int_expr_typed(_join_expr_tokens(tokens))) is not None
            and typed_int[1] is not None
            and typed_int[1] != kind
        ):
            return None
    try:
        value = literal(tokens)
        if kind in FORMATS:
            return struct_.unpack(FORMATS[kind], struct_.pack(FORMATS[kind], value))[0]
    except (struct_.error, ValueError, OverflowError):
        return None
    if isinstance(value, bytes):
        return value if kind in ("", "[]") else None
    return value if kind in ("", "bool") or isinstance(value, str) else None


def _substitute_consts(items: list[str], env: dict[str, tuple[str, int | float]]) -> tuple[list[str], bool]:
    """Replace bare identifier tokens matching already-resolved numeric/bool constants."""
    changed = False
    out: list[str] = []
    for tok in items:
        entry = env.get(tok)
        if entry is not None:
            ckind, cval = entry
            if ckind == "bool":
                out.append("true" if cval else "false")
            elif ckind in ("f32", "f64") and isinstance(cval, float) and math.isfinite(cval):
                val_s = f"{cval}{ckind}"
                if val_s.startswith("-"):
                    out.extend(["(", val_s, ")"])
                else:
                    out.append(val_s)
            elif isinstance(cval, int) and cval < 0:
                out.extend(["(", str(cval), ")"])
            else:
                out.append(str(cval))
            changed = True
        else:
            out.append(tok)
    return out, changed


def constants(texts: list[str]) -> list[Constant]:
    """The `const NAME: TYPE = VALUE` that are not inside a function."""
    found: list[Constant] = []
    pending: list[tuple[int, list[str]]] = []
    for i, text in enumerate(texts):
        t, off, depth = Tokens(text, file=i), False, 0
        while t.peek():
            token = t.take()
            depth += (token in ("(", "[", "{")) - (token in (")", "]", "}"))
            if token == "@target" and not depth and t.accept("("):
                off |= off_system(t.block())
            elif depth or token in (")", "]", "}", "pub", "priv"):
                continue
            elif token == "const":
                with contextlib.suppress(Unreadable):  # of a type that no constant of C has, such as a tuple
                    constant(t, text, found, off, pending)
                off = False
            elif not token.startswith("@"):
                off = False
    # Resolve references to earlier scalar constants in a single declaration-order pass
    # so forward and cyclic references stay unchecked.
    env: dict[str, tuple[str, int | float]] = {}
    pending_by_idx = dict(pending)
    for idx, c in enumerate(found):
        if c.value is None and idx in pending_by_idx:
            sub_items, changed = _substitute_consts(pending_by_idx[idx], env)
            val = typed(sub_items, c.type) if changed else None
            if val is not None:
                c.value = val
        if isinstance(c.value, (int, float)):
            env[c.name] = (c.type, c.value)
    return found


_CONT_TOKENS = frozenset({"+", "-", "*", "/", "%", "|", "&", "^", "<", ">", "=", "!", "~", ".", "as", ","})
_DECL_STARTERS = frozenset({"const", "pub", "priv", "fn", "struct", "enum", "extern", "use", "mod", "type", "impl"})


def _collect_const_tokens(t: Tokens, text: str) -> list[str]:
    """Collect tokens of a const initializer, continuing across lines for open delimiters or operators."""
    idx = t.at
    n = len(t.items)
    depth = 0
    items: list[str] = []
    while idx < n:
        end = text.find("\n", t.offsets[idx])
        stop = bisect.bisect_left(t.offsets, end) if end >= 0 else n
        if stop == idx:
            stop = idx + 1
        line_tokens = t.items[idx:stop]
        if ";" in line_tokens:
            items.extend(line_tokens[: line_tokens.index(";")])
            break
        for tok in line_tokens:
            depth += (tok in ("(", "[", "{")) - (tok in (")", "]", "}"))
        items.extend(line_tokens)
        idx = stop
        if idx >= n:
            break
        nxt = t.items[idx]
        if depth > 0 or (items and items[-1] in _CONT_TOKENS):
            continue
        if nxt in _DECL_STARTERS or nxt.startswith("@"):
            break
        if re.match(r"[^\w@]", nxt) or nxt == "as":
            continue
        break
    return items


def constant(
    t: Tokens,
    text: str,
    found: list[Constant],
    off: bool,
    pending: list[tuple[int, list[str]]] | None = None,
):
    start = t.at
    try:
        at, name = t.place(), t.take().removeprefix("r#")
        kind = t.type().name if t.accept(":") else ""
        if t.accept("=") and t.peek() and not off:
            items = _collect_const_tokens(t, text)
            value = typed(items, kind)
            found.append(Constant(name, kind, value, at))
            if value is None and pending is not None:
                pending.append((len(found) - 1, items))
    finally:
        t.at = start  # so that the brackets are counted
