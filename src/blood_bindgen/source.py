"""Read the `extern service` and `struct` declarations of Blood files that we did not generate."""

import bisect
import collections
import itertools
import math
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field

from .consteval import BITS, Parser, Scope, Type, Unknown, Value, evaluate, quoted

TOKEN = re.compile(
    r"""(//[^\r\n]*)"""
    r"""|r(?P<pounds>\#*)"[\s\S]*?"(?P=pounds)|'(?:\\.[^'\n]*|[^'\\\n])'"""
    r"""|->|@?(?:r\#)?[A-Za-z_]\w*(?:\.(?:r\#)?[A-Za-z_]\w*)*|\d\w*|\S"""
)
# Names with a meaning of their own here: a struct of the file with one of them goes by its full name.
BUILTIN = re.compile(r"[iu](8|16|32|64)|f32|f64|bool|C(Long|Nfds|Size|Ssize|Off|ULong|Str|Fn)|(Mut)?Ptr|Option|Ctx")


class Unreadable(Exception):
    at = (0, 0)  # (index of the file, line)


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
    align: int = 1  # the least that `@align` asks for


@dataclass
class Enum:
    name: str
    repr: str  # e.g. "i32", "u8", "C", or ""
    variants: list[tuple[str, int]]
    problem: str = ""
    at: tuple = field(default=(), compare=False)
    payloads: dict[str, tuple[Type, ...] | None] = field(default_factory=dict)


@dataclass
class Constant:
    name: str
    type: str  # "" if Blood infers it
    value: int | float | str | bytes | None  # None if it is not known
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


def _array_length(token: str) -> int:
    number = re.fullmatch(
        r"(0[xX][\da-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|\d[\d_]*)(?:[iu](?:8|16|32|64))?",
        token,
    )
    digits = number[1].replace("_", "") if number else ""
    base = {"0x": 16, "0o": 8, "0b": 2}.get(digits[:2].lower(), 10)
    body = digits[2:] if base != 10 else digits
    if not number or not body or len(body) > {2: 64, 8: 22, 10: 20, 16: 16}[base]:
        raise Unreadable(f"array length {token}")
    return int(body, base)


class Tokens:
    def __init__(self, text: str, labels: dict | None = None, file: int = 0, space: str = ""):
        self.labels = labels or {}  # of the files read together
        self.space = space  # the namespace, with a dot in front
        self.text = text
        found = list(lex(text))
        self.items = [text[start:end] for start, end in found]
        self.offsets = [start for start, _ in found]
        self.lines = [m.start() for m in re.finditer("\n", text)]
        self.file = file
        self.at = 0

    def place(self) -> tuple[int, int]:
        """The file and the line of the token just taken."""
        return self.file, bisect.bisect_left(self.lines, self.offsets[self.at - 1]) + 1

    def gap(self, at: int) -> str:
        """The space and comments before a token."""
        if not 0 < at < len(self.offsets):
            return ""
        return self.text[self.offsets[at - 1] + len(self.items[at - 1]) : self.offsets[at]]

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
                length = _array_length(self.peek())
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


class Uncompared(Exception):
    """Why a declaration that can be read is not compared."""


def member(body: Tokens, s: Struct):
    while body.peek() in ("pub", "priv"):
        s.private |= body.take() == "priv"
    name = body.take().removeprefix("r#")
    body.take(":")
    s.fields.append((name, body.type()))
    if body.accept("="):
        body.value()


def variant(body: Tokens, e: Enum):
    while body.peek().startswith("@"):
        body.take()
        if body.accept("("):
            body.block()
    name = body.take().removeprefix("r#")
    if body.accept("("):
        types = []
        while not body.accept(")"):
            types.append(body.type())
            if not body.accept(","):
                body.take(")")
                break
        e.payloads[name] = tuple(types)
        e.problem = e.problem or "enum has payload variants"
    elif body.accept("{"):
        body.block()
        e.payloads[name] = None
        e.problem = e.problem or "enum has payload variants"
    value = e.variants[-1][1] + 1 if e.variants else 0
    if body.accept("="):
        found = evaluated(body, Type(next((x for x in e.repr.split() if x in BITS), "i64")))
        if not found:
            raise Uncompared(f"variant {name} has a non-literal discriminant")
        value = found.data
    e.variants.append((name, value))


# keyword -> (its class, what reads one item of the body, how messages call the items, what it is without a body)
COMPOSITES = {
    "struct": (Struct, member, "fields", "not a struct with named fields"),
    "enum": (Enum, variant, "variants", "not an enum with variants"),
}


def composite(t: Tokens, keyword: str, layout: str) -> Struct | Enum:
    """The struct or enum whose name comes next."""
    kind, read_item, items, bare = COMPOSITES[keyword]
    at = t.place()
    name = f"{t.space}.{t.take()}".replace("r#", "")
    found = kind(t.labels.get(name, name), layout, [], at=at)
    if t.accept("<"):
        found.problem = f"generic {keyword}"
        while t.take() != ">":
            pass
    if not t.accept("{"):
        found.problem = bare
        return found
    body = Tokens("", t.labels, space=t.space)
    body.items = [*t.block(), "}"]
    try:
        while not body.accept("}"):
            read_item(body, found)
            body.accept(",")
    except Uncompared as e:
        found.problem = str(e)
    except Unreadable as e:
        found.problem = f"could not read the {items}: {e}"
    return found


def read(texts: list[str]) -> tuple[list[Function], dict[str, Struct], dict[str, Enum], dict[str, Type | None]]:
    functions, structs, enums, refined = [], {}, {}, {}
    names = labels(texts)
    for i, text in enumerate(texts):
        t = Tokens(text, names, i)
        try:
            declarations(t, functions, structs, enums, refined)
        except Unreadable as e:
            e.at = t.place()
            raise
    return functions, structs, enums, refined


def declarations(
    t: Tokens,
    functions: list[Function],
    structs: dict[str, Struct],
    enums: dict[str, Enum],
    refined: dict[str, Type | None],
):
    layout, seen, align = "", set(), []  # the attributes of the declaration that follows them
    while t.peek():
        token = t.take()
        if token.startswith("@"):
            inside = t.block() if t.accept("(") else []
            if token == "@repr":  # "C , align ( 16 )" is not plain C
                layout = " ".join(inside).removesuffix(" , nopad")
            elif token == "@align":
                align = inside
            else:
                seen.add("off" if token == "@target" and off_system(inside) else token)
            continue
        if token in ("pub", "priv", "linear", "shareable"):
            if t.accept("("):
                t.block()
            continue
        if token == "namespace":
            t.space = f".{t.take()}".replace("r#", "")
        elif token == "type" and "off" not in seen:
            # A single named base. Leave conflicting declarations unresolved.
            match t.items[t.at : t.at + 4]:
                case [_, "=", _, "where"]:
                    name = t.type().name
                    t.take("=")
                    base = t.type()
                    refined[name] = base if refined.get(name, base) == base else None
        elif token == "extern" and t.accept("service"):
            name = t.take()
            if t.accept("default"):  # its layer
                t.take()
            t.take("{")
            found = service(t, name)
            for f in found:
                f.problem = INDIRECT if "@indirect" in seen else f.problem
            functions += [] if "off" in seen else found
        elif token in COMPOSITES and re.fullmatch(r"[A-Za-z_r][\w.#]*", t.peek()):
            found, known = composite(t, token, layout), structs if token == "struct" else enums
            if align and token == "struct":
                found.align = int(align[0]) if len(align) == 1 and re.fullmatch("[0-9]{1,9}", align[0]) else 0
                if found.align.bit_count() != 1:
                    found.problem = "@align without a power of two"
            if "off" not in seen:
                if known.get(found.name, found) != found:
                    found.problem = "declared more than once, with differences"
                known[found.name] = found
        layout, seen, align = "", set(), []


def evaluated(t: Tokens, want: Type | None, scope: Scope | None = None) -> Value | None:
    """The value of the expression that starts here, or None if it is not known."""
    try:
        return evaluate(Parser(t).expression(), want, scope or Scope())
    except (Unknown, Unreadable, RecursionError):
        return None


def plain(value: Value | None) -> int | float | str | bytes | None:
    """A number, a string or bytes as C could have them: `true` is 1."""
    if not value or isinstance(value.data, (dict, list)) or isinstance(value.data, str) and value.type != Type("str"):
        return None
    return int(value.data) if isinstance(value.data, bool) else value.data


def typed(tokens: list[str], kind: str) -> int | float | str | bytes | None:
    t = Tokens("")
    t.items = tokens
    value = evaluated(t, Type(kind))
    return None if t.peek() else plain(value)


def initializers(t: Tokens) -> Iterator[None]:
    """Stops at the name of each `const` that is not inside a function or for another system."""
    off, depth = False, 0
    while t.peek():
        token = t.take()
        depth += (token in ("(", "[", "{")) - (token in (")", "]", "}"))
        if depth or token in (")", "]", "}", "pub", "priv"):
            continue
        if token == "namespace":
            t.space = f".{t.peek()}".replace("r#", "")
        elif token == "@target" and t.accept("("):
            off |= off_system(t.block())
        elif token == "const" and not off:
            at = t.at
            yield
            t.at = at  # so that the brackets are counted
        if not token.startswith("@"):
            off = False


def constant(t: Tokens) -> tuple[Constant, tuple | None, Type] | None:
    """The `const` whose name comes next, if it has a type that can be read and an initializer."""
    at, name = t.place(), t.take().removeprefix("r#")
    kind = Type("")
    try:
        if t.accept(":"):
            kind = Type("()", tuple(x for _, x in t.arguments())) if t.accept("(") else t.type()
    except Unreadable:
        return None
    if not t.accept("=") or not t.peek():
        return None
    try:
        node = Parser(t).expression()
    except (Unknown, Unreadable, RecursionError):
        node = None
    if t.peek() not in ("", ";") and "\n" not in t.gap(t.at):
        node = None
    return Constant(name, kind.name, None, at), node, kind if kind.name else Type("i64")


def constants(texts: list[str]) -> list[Constant]:
    """The `const NAME: TYPE = VALUE` that are not inside a function. A value can use any other constant."""
    names = labels(texts)
    _, structs, enums, refined = read(texts)
    scope = Scope()
    for full, name in names.items():
        if s := structs.get(name):
            scope.structs[full] = None if s.problem else (Type(name), dict(s.fields))
        if e := enums.get(name):
            scope.enums[full] = (
                None
                if e.problem and e.problem != "enum has payload variants"
                else (Type(name), {variant for variant, _ in e.variants})
            )
            scope.enum_payloads[full] = e.payloads
    files = [Tokens(text, names, i) for i, text in enumerate(texts)]
    declared = collections.Counter(f"{t.space}.{t.peek()}".replace("r#", "") for t in files for _ in initializers(t))
    scope.values = dict.fromkeys(declared)
    items = []
    for t in files:
        t.at, t.space = 0, ""
        for _ in initializers(t):
            full = f"{t.space}.{t.peek()}".replace("r#", "")
            if read_one := constant(t):
                c, node, want = read_one
                base = refined.get(want.name)
                if base and not base.args and base.name in (*BITS, "f32", "f64", "bool", "str"):
                    c.type, want = base.name, base
                items.append((full, t.space, c, node, want))
                if node and declared[full] == 1:
                    scope.values[full] = (node, want, t.space)
    for full, space, c, node, want in items:
        scope.space, entry = space, scope.values[full]
        try:
            if declared[full] == 1 and isinstance(entry, tuple):
                entry = scope.find(scope.values, full[len(space) + 1 :])
            elif declared[full] != 1:
                entry = evaluate(node, want, scope) if node else None
        except (Unknown, RecursionError):
            entry = None
        c.value = plain(entry)
    return [c for _, _, c, _, _ in items if c.type != "()"]
