"""Compare Blood declarations with a C header: what cannot be compared is `unchecked`, never `correct`."""

import difflib
import math
import os
import pathlib
import re
import struct
import tempfile
from dataclasses import replace
from functools import partial

from clang import cindex
from clang.cindex import CursorKind as K
from clang.cindex import TypeKind as T

from . import blood, comments, layout, probes, source, target
from .ctype import (
    ARRAY_TYPES,
    CHARS,
    FUNCTION_TYPES,
    INTS,
    Skip,
    anonymous,
    const_target,
    innermost,
    is_va_list,
    read_only,
)
from .header import Reader, balanced
from .model import Failure, Record, Storage, has_storage
from .source import Type

# Blood scalar -> (class, size, signed). Sizes are those of std.mem.size_of on the supported platforms.
SCALARS = {f"{s}{bits}": ("int", bits // 8, s == "i") for s in "iu" for bits in (8, 16, 32, 64)}
SCALARS |= {"f32": ("float", 4, True), "f64": ("float", 8, True), "bool": ("bool", 1, False)}
SCALARS |= {
    name: ("int", 8, name not in ("CULong", "CSize")) for name in ("CLong", "CSsize", "COff", "CULong", "CSize")
}
C_SCALARS = {**SCALARS, "long": SCALARS["i64"], "ulong": SCALARS["u64"]}  # by the names of `INTS`
POINTERS = ("Ptr", "MutPtr", "CFn")
C_POINTERS = (T.POINTER, T.OBJCOBJECTPOINTER, T.OBJCID, T.OBJCCLASS)
REFERENCES = (T.LVALUEREFERENCE, T.RVALUEREFERENCE)
FOREIGN = (*REFERENCES, T.MEMBERPOINTER, T.NULLPTR, T.BLOCKPOINTER)  # they hold an address, but are no pointers of C
UNTYPED = (Type("()"), Type("u8"), Type("i8"))
BYTES = (*CHARS, T.SCHAR, T.UCHAR)
UNION = "C , union"  # as source reads `@repr(C, union)`
# Conventions that pass arguments unlike the one of Blood, as clang spells them.
CONVENTIONS = re.compile(r"\b(ms_abi|vectorcall|regcall|swiftcall|swiftasynccall|preserve_(most|all|none))\b")
# `noexcept` changes no call.
THROWS = re.compile(r" (noexcept|throw\(\))")
SOURCES = (".c", ".cc", ".cpp", ".cxx", ".c++", ".m", ".mm")
PADDING = re.compile(r"_*(pad|padding|reserved|unused|spare)[_\d]*", re.I)
ADDRESS = source.Struct("Address", "C", [("bits", Type("u64"))])  # the helper that stands for any pointer


def address(s: source.Struct | None) -> bool:
    """Whether it is `Address`, which each generated package declares again."""
    return bool(s) and source.last(s.name) == "Address" and (s.repr, s.fields) == (ADDRESS.repr, ADDRESS.fields)


class Wrong(Exception):
    pass


class Unknown(Exception):
    pass


class Suspect(Unknown):
    """Cannot be judged in a file written by hand, but `generate` never writes it: `verify` rejects it."""


def integer(c) -> str | None:
    """As `INTS`, and also the character types of C++, which C has as typedefs of integers."""
    if c.kind == T.WCHAR:
        return "u32" if target.arm() and not target.apple() else "i32"
    if c.kind == T.UNEXPOSED and c.spelling.split()[-1] == "char8_t":  # libclang does not name it
        return "u8"
    return {T.CHAR16: "u16", T.CHAR32: "u32"}.get(c.kind, INTS.get(c.kind))


def elements(count: int):
    """The elements of an array to compare. The ends of a long one tell its length."""
    return range(count) if count <= 1024 else (0, count - 1)


def text(t: Type) -> str:
    if t.name == "[]":
        return f"[{text(t.args[0])}]" if t.extra is None else f"[{text(t.args[0])}; {t.extra}]"
    if t.name == "fn":
        args = ", ".join(f"{mode} {text(a)}".lstrip() for mode, a in t.args)
        return f"fn({args})" + (f" -> {text(t.extra)}" if t.extra else "")
    return t.name + (f"<{', '.join(map(text, t.args))}>" if t.args else "")


def option(t: Type) -> Type:
    return t.args[0] if t.name == "Option" and len(t.args) == 1 else t


def unqualified(c):
    """The record type without `const` or `volatile`."""
    return c.get_canonical().get_declaration().type.get_canonical()


def copied(t) -> bool:
    """Whether C++ passes a plain struct as C does: one that it can neither copy nor move goes by address."""
    d = t.get_canonical().get_declaration()
    if cindex.conf.lib.clang_getSpecializedCursorTemplate(d):  # an instance does not list its members
        return False
    inside = list(d.get_definition().get_children())
    if any(c.is_copy_constructor() or c.is_move_constructor() or c.spelling == "operator=" for c in inside):
        return False
    parts = [*t.get_canonical().get_fields(), *(c for c in inside if c.kind == K.CXX_BASE_SPECIFIER)]
    return all(copied(x) for x, _ in (innermost(c.type) for c in parts) if x.kind == T.RECORD)


def functions(cursor):
    """Every global function, also in a namespace or `extern "C"`, and also one that `__asm__` renames."""
    for c in cursor.get_children():
        if comments.kind(c) == K.FUNCTION_DECL:
            yield c
        elif comments.kind(c) in (K.LINKAGE_SPEC, K.UNEXPOSED_DECL, K.NAMESPACE):
            yield from functions(c)


class Standard(Reader):
    """Reads the header as a given standard of its language, such as `c++20`."""

    def __init__(self, std: str | None, *args):
        self.std = std
        super().__init__(*args)

    def parse(self, *args):
        if self.std and f"-std={self.std}" not in self.cflags:
            self.cflags.append(f"-std={self.std}")  # the C that evaluates constants reads it too
        try:
            return super().parse(*args)
        except cindex.TranslationUnitLoadError as e:
            fix = "pass a --std of the language of the file: C++ is read from .cpp, .cc or .hpp"
            raise Failure("clang could not parse the header", fix, [f"--std={self.std}: {e}"]) from e


def plain(t) -> bool:
    """A struct of aligned scalars and pointers: it needs nothing from the model of `generate`."""
    d = t.get_canonical().get_declaration()
    return d.kind != K.UNION_DECL and not any(
        f.is_bitfield()
        or innermost(f.type)[0].kind == T.RECORD
        or f.get_field_offsetof() % (8 * max(f.type.get_align(), 1))
        for f in t.get_canonical().get_fields()
    )


def homonyms(cursor) -> set[str]:
    """The names that two struct or union definitions have, as a tag or as a typedef, unless all are `plain`."""
    found: dict[str, dict] = {}
    todo = [cursor]
    while todo:
        for c in todo.pop().get_children():
            kind, t = comments.kind(c), None
            if kind in (K.STRUCT_DECL, K.UNION_DECL, K.CLASS_DECL) and c.is_definition():
                t = c.type
            elif kind == K.TYPEDEF_DECL and c.underlying_typedef_type.get_canonical().kind == T.RECORD:
                t = c.underlying_typedef_type
            if t and c.spelling:
                found.setdefault(c.spelling, {})[t.get_canonical().get_declaration().hash] = t
            if kind in (K.LINKAGE_SPEC, K.UNEXPOSED_DECL, K.NAMESPACE, K.STRUCT_DECL, K.UNION_DECL, K.CLASS_DECL):
                todo.append(c)
    return {name for name, records in found.items() if len(records) > 1 and not all(map(plain, records.values()))}


def scoped(cursor, prefix: str = ""):
    """(qualified name, cursor) of each constant and enumerator that C++ has at namespace scope."""
    for c in cursor.get_children():
        kind = comments.kind(c)
        if kind == K.NAMESPACE:  # one without a name adds nothing to a qualified name
            named = c.spelling and not c.is_anonymous()
            yield from scoped(c, f"{prefix}::{c.spelling}" if named else prefix)
        elif kind in (K.LINKAGE_SPEC, K.UNEXPOSED_DECL):  # `extern "C"` is not a scope
            yield from scoped(c, prefix)
        elif kind == K.ENUM_DECL and not c.is_scoped_enum():
            yield from ((f"{prefix}::{e.spelling}", e) for e in c.get_children())
        elif kind == K.VAR_DECL and innermost(c.type)[0].is_const_qualified():
            if c.semantic_parent != c.lexical_parent:  # defines a member of a class or of another namespace
                continue
            yield f"{prefix}::{c.spelling}", c


# C++ has no `_Generic`, so templates name the kind: 0 is not a number. `constexpr` makes clang compute each value
# here. A macro of the header may be called `T` or `v`, hence the prefixes.
CPP = r"""
#undef static
#undef constexpr
#undef bool
template<int bindgen_n> struct bindgen_is { static const int bindgen_value = bindgen_n; };
template<class bindgen_p> struct bindgen_promoted : bindgen_is<0> {};
template<> struct bindgen_promoted<int> : bindgen_is<6> {};
template<> struct bindgen_promoted<unsigned> : bindgen_is<7> {};
template<> struct bindgen_promoted<long> : bindgen_is<8> {};
template<> struct bindgen_promoted<long long> : bindgen_is<8> {};
template<> struct bindgen_promoted<unsigned long> : bindgen_is<9> {};
template<> struct bindgen_promoted<unsigned long long> : bindgen_is<9> {};
template<> struct bindgen_promoted<float> : bindgen_is<10> {};
template<> struct bindgen_promoted<double> : bindgen_is<11> {};
// A class that converts to a number is not one.
template<class bindgen_t, class bindgen_p> struct bindgen_kind
    : bindgen_is<__is_class(bindgen_t) || __is_union(bindgen_t) ? 0 : bindgen_promoted<bindgen_p>::bindgen_value> {};
template<class bindgen_p> struct bindgen_kind<char, bindgen_p> : bindgen_is<(char)-1 < 0 ? 1 : 2> {};
template<class bindgen_p> struct bindgen_kind<signed char, bindgen_p> : bindgen_is<1> {};
template<class bindgen_p> struct bindgen_kind<unsigned char, bindgen_p> : bindgen_is<2> {};
template<class bindgen_p> struct bindgen_kind<short, bindgen_p> : bindgen_is<3> {};
template<class bindgen_p> struct bindgen_kind<unsigned short, bindgen_p> : bindgen_is<4> {};
template<class bindgen_p> struct bindgen_kind<bool, bindgen_p> : bindgen_is<5> {};
template<class bindgen_t> bindgen_t bindgen_decay(const bindgen_t &);
template<class bindgen_t> constexpr unsigned long long bindgen_bits(bindgen_t bindgen_x) {
    return (unsigned long long)bindgen_x; }
constexpr unsigned long long bindgen_bits(float bindgen_x) { return __builtin_bit_cast(unsigned, bindgen_x); }
constexpr unsigned long long bindgen_bits(double bindgen_x) {
    return __builtin_bit_cast(unsigned long long, bindgen_x); }
static void bindgen_one(bool) {}
#define BINDGEN_GLOBAL extern "C" __attribute__((used)) constexpr
#define BINDGEN_NUMBER(i, x) _Static_assert(sizeof((bindgen_one(x), 0)), ""); \
    BINDGEN_GLOBAL int bindgen_k##i = bindgen_kind<__decltype(bindgen_decay((x))), __decltype(+(x))>::bindgen_value; \
    _Static_assert(bindgen_k##i, ""); BINDGEN_GLOBAL unsigned long long bindgen_v##i = bindgen_bits(+(x));
#define BINDGEN_STRING(i, x) _Static_assert(sizeof(x), ""); BINDGEN_GLOBAL char bindgen_v##i[] = x;
"""


def compile_cpp(reader: Reader, exprs: list[str], macro: str, moved: bool = False) -> dict:
    """As `probes.compile_constants`, in the C++ of the file. What fails is left out."""
    head = f'#include "{reader.header}"\n{CPP}'
    epoch = "86401" if os.environ.get("SOURCE_DATE_EPOCH") == "0" else "0"
    env = {**os.environ, "SOURCE_DATE_EPOCH": epoch} if moved else None
    with tempfile.TemporaryDirectory() as tmp:
        unit = pathlib.Path(tmp, "constants.mm" if reader.language.startswith("objective") else "constants.cpp")
        lines_file = pathlib.Path(tmp, "elsewhere.h") if moved else unit
        first_line = 9000 if moved else head.count("\n") + 1

        def build(some):
            body = "".join(f"{macro}({i}, {x})\n" for i, x in enumerate(some))
            if moved:
                unit.write_text(head + 'enum { bindgen_moved = __COUNTER__ };\n#include "elsewhere.h"\n')
                lines_file.write_text("#line 9000\n" + body)
            else:
                unit.write_text(head + body)
            args = ["-ferror-limit=0", *reader.cflags, "-S", "-emit-llvm", "-O0", str(unit), "-o", "-"]
            return probes.clang(*args, env=env)

        # An error on no line of ours, as before C++11: nothing can be told.
        left, r = probes.drop_failing(exprs, build, str(lines_file), first_line, lambda some, _: some)
        if not left:
            return {}
        # Name the variables as `read_constants` knows those of C.
        ours = r"^@(bindgen_[kv]\d+) = (?:dso_local )?"
        ir = re.sub(ours, r"@bindgen_constants.\1 = internal ", r.stdout, flags=re.M)
        return probes.read_constants(ir, left, macro)


def evaluate_cpp(reader: Reader, exprs: list[str]) -> dict:
    """{expression: Constant} of those that are one number or string."""
    values = {}
    for macro in ("BINDGEN_NUMBER", "BINDGEN_STRING"):
        first = compile_cpp(reader, [x for x in exprs if x not in values], macro)
        again = compile_cpp(reader, list(first), macro, moved=True)  # `__LINE__` and friends are not constants
        values |= {x: c for x, c in first.items() if again.get(x) == c}
    return values


def cpp_names(reader: Reader, wanted: list, macros: dict):
    """(name -> cursor, name -> expression, name -> why not compared) for the constants of a C++ file."""
    declared: dict[str, dict] = {}
    for qualified, c in scoped(reader.tu.cursor):
        system = cindex.conf.lib.clang_Location_isInSystemHeader(c.location)
        if c.spelling in wanted and not (system and qualified.count("::") > 1):  # not the insides of `std`
            declared.setdefault(c.spelling, {})[qualified] = c
    test = "".join(f"#ifdef {n}\nbindgen_defined_{n}\n#endif\n" for n in macros)
    args = ["-E", "-P", *reader.cflags, "-x", reader.language, "-"]
    out = probes.clang(*args, source=f'#include "{reader.header}"\n{test}').stdout
    defined = set(re.findall(r"^bindgen_defined_(\S+)$", out, re.M))
    definitions = {c.spelling: c for c in reader.top if c.kind == K.MACRO_DEFINITION}
    brackets: dict = {}
    theirs, exprs, why = {}, {}, {}
    for name in wanted:
        macro, found = macros.get(name), declared.get(name, {})
        itself = macro and [t.spelling for t in macro.get_tokens()][1:] in ([name], ["(", name, ")"])
        if macro and not itself and (name in defined or not found):  # the macro replaces the name everywhere
            theirs[name] = macro
            if balanced(name, definitions, brackets):
                exprs[name] = name
            else:  # it would break the lines after it
                why[name] = "not a value"
        elif len(found) > 1:
            theirs[name], why[name] = macro, f"C++ has {' and '.join(sorted(found))}"
        elif found:
            ((qualified, c),) = found.items()
            theirs[name], exprs[name] = c, qualified
    return theirs, exprs, why


def as_in_c(types):
    """Whatever C++ passes in its own way is not compared."""
    for t in (t.get_canonical() for t in types):
        if t.kind in REFERENCES:
            raise Unknown(f"C++ has a reference, {t.spelling}")
        if t.kind == T.RECORD and not (t.is_pod() and copied(t)):
            raise Unknown(f"C++ may pass {t.spelling} by address, because it is not a plain struct")


def add(names: dict, name: str, t):
    """A name that two namespaces of C++ give to different types tells nothing: it leads to None."""
    names[name] = t if names.get(name, t) == t else None


def norm(name: str) -> str:
    return name.replace("_", "").lower()


def is_union(t) -> bool:
    return t.get_canonical().get_declaration().kind == K.UNION_DECL


def storage(field: str, t: Type) -> bool:  # one that `generate` made for bit-fields and unaligned members
    return bool(re.fullmatch(r"bits\d+_+\[u\d+; \d+\]", field + text(t)))


def read_only_loan(c, why: str = "Blood lends it read-only") -> Unknown:
    return Suspect(f"C takes {c.spelling}, not const, and {why}: C may write to it")


def c_names(t) -> set[str]:
    """Every member name inside a C type."""
    t = t.get_canonical()
    if t.kind in ARRAY_TYPES:
        return c_names(t.element_type)
    fields = t.get_fields() if t.kind == T.RECORD else []
    return {n for f in fields for n in c_names(f.type) | ({f.spelling} if not anonymous(f.type) else set())}


def places(leaves: list, prefixed: bool) -> dict[str, set]:
    """Name -> the values of (path, inner names) that it leads to, also without a shared prefix if `prefixed`."""
    names: dict[tuple, set] = {}
    for path, _ in leaves:
        for depth, name in enumerate(path):
            names.setdefault(path[:depth], set()).add(name)
    cut = {}
    for parent, inside in names.items():
        prefixes = {re.match(r"(?:[a-zA-Z]+_)?", name)[0] for name in inside}
        cut[parent] = len(prefixes.pop()) if prefixed and len(inside) > 1 and len(prefixes) == 1 else 0
    out: dict[str, set] = {}
    for i, (path, inner) in enumerate(leaves):
        parts = [(name, name[cut[path[:depth]] :]) for depth, name in enumerate(path) if not name.isdigit()]
        keys = {*inner, *(x for pair in parts for x in pair)}
        if len(parts) == len(path):  # `m1` is not `m[1]`, which C counts from 0
            keys |= {norm("".join(x)) for x in zip(*parts, strict=True)}
        if parts and not path[-1].isdigit():
            keys |= {f".{x}" for x in parts[-1]}  # the last names also count by themselves
        for key in keys | {norm(k) for k in keys}:
            out.setdefault(key, set()).add(i)
    return out


def moved(ours: list, theirs: list) -> list[str]:
    """Blood names that C has elsewhere; a name may lead to fewer values, which other names then hold."""
    mine = places(ours, False)
    cs = places(theirs, True) | places(theirs, False)  # a name in full goes first
    found = []
    for name, at in mine.items():
        there = cs.get(name)
        if not there or at == there or PADDING.fullmatch(name.lstrip(".")):
            continue
        stretch = max(there) - min(there) + 1 == len(there)
        if at - there or (stretch and (len(at) > 1 or min(at) == min(there))):
            found.append(name.lstrip("."))
    return list(dict.fromkeys(found))


def stated(notes: list) -> dict:
    return {"not_stated": sorted(set(notes))} if notes else {}


class Checker:
    def __init__(
        self,
        reader: Reader,
        structs: dict,
        chosen: dict,
        tokens: list[str],
        strict: bool = False,
        enums: dict[str, source.Enum] | None = None,
    ):
        self.reader, self.structs, self.enums = reader, structs, enums or {}
        self.strict = strict  # for a file that `generate` wrote
        self.tokens = "\0".join(["", *tokens, ""])
        self.functions, typedefs, tags = {}, {}, {}  # symbol -> cursor; C name -> type
        enum_typedefs, enum_tags = {}, {}
        self.parameters: dict[str, list] = {}  # symbol -> names, from the last declaration that has them all
        # The last `__asm__` renames the declarations before it too.
        symbols = {c.get_usr(): target.symbol(c.mangled_name) for c in functions(reader.tu.cursor)}
        self.renamed: dict[str, dict] = {}  # name of a function -> {the other symbol that C calls: cursor}
        types: dict[tuple, dict] = {}  # who declares a symbol -> {declaration: its type}
        for c in functions(reader.tu.cursor):
            symbol = symbols[c.get_usr()]
            if "++" in reader.language and symbol != c.spelling and (symbol or "").startswith("_Z"):
                continue  # not `extern "C"`: Blood does not write a mangled name
            internal = cindex.LinkageKind.INTERNAL
            if alias := symbol != c.spelling:
                self.renamed.setdefault(c.spelling, {})[symbol] = c
            if c.linkage != internal:  # by one name, and then by the own name or by any other
                for key in ((c.spelling, symbol), (not alias, symbol)):
                    types.setdefault(key, {})[c.get_usr()] = THROWS.sub("", c.type.get_canonical().spelling)
            other = self.functions.get(symbol)
            # Neither a `static` wrapper nor another name for the symbol hides the function of the library.
            if other and other.linkage != internal and (c.linkage == internal or alias and other.spelling == symbol):
                continue
            self.functions[symbol] = c  # the last declaration knows the most
            names = [a.spelling for a in c.get_arguments()]
            if all(names):
                self.parameters[symbol] = names
        self.clashing = {key for key, found in types.items() if len(set(found.values())) > 1}
        self.variables: set[str] = set()
        self.macros: set[str] = set()
        for c in reader.top:
            if c.kind == K.TYPEDEF_DECL:
                canon = c.underlying_typedef_type.get_canonical()
                if canon.kind == T.RECORD:
                    add(typedefs, c.spelling, unqualified(c.underlying_typedef_type))
                elif canon.kind == T.ENUM:
                    add(enum_typedefs, c.spelling, canon)
            elif c.kind == K.VAR_DECL:
                self.variables.update(filter(None, (c.spelling, target.symbol(c.mangled_name))))
            elif c.kind == K.MACRO_DEFINITION and c.location.file:
                self.macros.add(c.spelling)
        self.scan_tags(reader.top, tags, enum_tags)
        # Names that several C++ records have, in two namespaces or classes.
        self.homonyms = homonyms(reader.tu.cursor) if "++" in reader.language else set()
        typedefs, tags = ({n: t for n, t in names.items() if t} for names in (typedefs, tags))
        enum_typedefs, enum_tags = ({n: t for n, t in names.items() if t} for names in (enum_typedefs, enum_tags))
        self.records = [*typedefs.items(), *tags.items()]
        self.spelled = {t.spelling: t for _, t in self.records}
        self.chosen = {}
        self.chosen_enums = {}
        for name, c in chosen.items():
            short = c.split()[-1]
            if name in self.enums:
                first, second = (enum_tags, enum_typedefs) if " " in c else (enum_typedefs, enum_tags)
                found = first.get(short, None if strict else second.get(short))
                if found is not None:
                    self.chosen_enums[name] = found
                    continue
            first, second = (tags, typedefs) if " " in c else (typedefs, tags)
            found = first.get(short, None if strict else second.get(short))
            if name in structs and found is not None:
                self.chosen[name] = found
            elif not strict:  # `generate` may name a struct that C only declares inside a parameter list
                if name not in structs and name not in self.enums:
                    side, missing, candidates = "Blood struct or enum", name, structs.keys() | self.enums.keys()
                else:
                    side, missing = "C struct, union or enum", short
                    candidates = tags.keys() | typedefs.keys() | enum_tags.keys() | enum_typedefs.keys()
                matches = difflib.get_close_matches(missing, candidates, n=1)
                detail = f"{name}={c}: unknown {side} {missing}"
                if matches:
                    detail += f"; did you mean {matches[0]}?"
                raise Failure("unknown name in --struct", "pass --struct BloodStruct=CStruct", [detail])
        self.uses: dict[str, list] = {}  # Blood struct -> C records it stands for in signatures
        self.pointer_uses: set[str] = set()  # Blood structs passed to C behind a single-object pointer
        self.non_pointer_uses: set[str] = set()  # passed by value, as an array, or behind a pointer from C
        self.embedded: set[str] = set()  # Blood structs embedded by value in another @repr(C) struct or union
        for s in structs.values():
            if s.repr in ("C", UNION) or s.name in chosen:
                for _, t in s.fields:
                    while t.name == "[]":
                        t = t.args[0]
                    if t.name in structs:
                        self.embedded.add(t.name)
        self.needed: list = []  # (Blood struct, C record) pairs that `settle` has to compare
        self.compared: dict = {}  # their results
        self.ours: set = set()  # Blood structs that C only sees as `void *`
        self.notes: list = []  # what a declaration does not state, so nothing could be compared

    def scan_tags(self, cursors, tags: dict, enum_tags: dict | None = None):
        """Also the structs, unions and enums declared inside others, which are global in C."""
        for c in cursors:
            kind = comments.kind(c)
            if kind in (K.STRUCT_DECL, K.UNION_DECL, K.CLASS_DECL):
                # A struct that only a typedef names has no tag, but newer libclang spells it like one.
                if "++" in self.reader.language or c.type.spelling.startswith(("struct ", "union ")):
                    add(tags, c.spelling, c.type.get_canonical())
                self.scan_tags(c.get_children(), tags, enum_tags)
            elif kind == K.ENUM_DECL and enum_tags is not None and c.spelling:
                add(enum_tags, c.spelling, c.type.get_canonical())

    def named(self, name: str) -> list:
        """The records that the name points to: any similar one by hand, and only the chosen one if `strict`."""
        if self.strict:
            return [self.chosen[name]] if name in self.chosen else []
        return [t for n, t in self.records if norm(n) == norm(source.last(name))]

    def record(self, c):
        """A record type; if `strict`, the structs of one name in parameter lists are one, as `generate` binds them."""
        c = unqualified(c)
        return self.spelled.setdefault(c.spelling, c) if self.strict and "(" not in c.spelling else c

    def declared(self, t: Type):
        """A type that the files do not declare can be anything."""
        if t.name == "str":
            raise Unknown("str cannot cross the C ABI: use std.ffi.CStr or [u8]")
        if t.name not in (*SCALARS, *POINTERS, *self.structs, *self.enums, "()", "[]", "CStr", "Option", "fn"):
            raise Unknown(f"{text(t)} is not declared in the files given")

    def compare_enum(self, e: source.Enum, c):
        """Compare a C-like Blood @repr(<int>) enum against a C enum type."""
        if e.problem:
            raise Unknown(f"{e.name}: {e.problem}")
        if e.repr not in SCALARS or SCALARS[e.repr][0] != "int":
            raise Unknown(f"{e.name} is an enum in Blood without an integer @repr")
        if c.kind != T.ENUM:
            raise Wrong(f"Blood has enum {e.name}, C has {c.spelling}")
        if c.get_size() < 0:
            raise Unknown(f"{c.spelling} is declared without its values")
        decl = c.get_declaration()
        number = INTS.get(decl.enum_type.get_canonical().kind)
        if not number:
            raise Unknown(f"C type {c.spelling}")
        c_variants = [
            (ch.spelling, ch.enum_value) for ch in decl.get_children() if comments.kind(ch) == K.ENUM_CONSTANT_DECL
        ]
        if not C_SCALARS[number][2]:
            mask = 1 << (8 * c.get_size())
            c_variants = [(n, v % mask) for n, v in c_variants]
        _, size, signed = SCALARS[e.repr]
        low = -(1 << (8 * size - 1)) if signed else 0
        high = low + (1 << (8 * size))
        if size != c.get_size():
            raise Wrong(f"enum {e.name} is @repr({e.repr}) ({size} bytes), {c.spelling} is {c.get_size()} bytes")
        if c_variants:
            if not all(low <= v < high for _, v in c_variants):
                raise Wrong(f"enum {e.name} is @repr({e.repr}), which cannot hold all values of {c.spelling}")
        else:
            if signed != C_SCALARS[number][2]:
                if (e.repr, number) == ("i32", "u32") and not decl.is_scoped_enum():
                    raise Unknown(f"{c.spelling} has no values")
                raise Wrong(f"enum {e.name} is @repr({e.repr}), {c.spelling} is {number}")
            raise Unknown(f"{c.spelling} has no values")
        if not e.variants:
            raise Unknown(f"enum {e.name} has no variants")
        if not all(low <= v < high for _, v in e.variants):
            raise Wrong(f"enum {e.name} has a variant value outside @repr({e.repr})")
        c_by_norm: dict[str, list[tuple[str, int]]] = {}
        for cn, cv in c_variants:
            c_by_norm.setdefault(norm(cn), []).append((cn, cv))
        prefix = os.path.commonprefix([cn for cn, _ in c_variants]) if len(c_variants) > 1 else ""
        prefix = prefix[: prefix.rfind("_") + 1] if "_" in prefix else ""
        c_by_short: dict[str, list[tuple[str, int]]] = {}
        if prefix:
            for cn, cv in c_variants:
                c_by_short.setdefault(norm(cn[len(prefix) :]), []).append((cn, cv))
        c_values = {cv for _, cv in c_variants}
        b_values = {bv for _, bv in e.variants}
        for bn, bv in e.variants:
            key = norm(bn)
            matches = c_by_norm.get(key) or c_by_short.get(key)
            if not matches:
                matches = [(cn, cv) for cn, cv in c_variants if "_" in cn and norm(cn.split("_", 1)[1]) == key]
            if matches and len(matches) == 1:
                cn, cv = matches[0]
                if bv != cv:
                    raise Wrong(f"enum {e.name}: {bn} is {bv} in Blood, {cn} is {cv} in C")
            elif bv not in c_values:
                raise Wrong(f"enum {e.name}: {bn} = {bv} does not match any value in {c.spelling}")
            else:
                raise Unknown(f"enum {e.name}: variant {bn} could not be matched to a C enumerator in {c.spelling}")
        missing = [(cn, cv) for cn, cv in c_variants if cv not in b_values]
        if missing:
            cn, cv = missing[0]
            raise Wrong(f"enum {e.name} is missing {cn} = {cv} from {c.spelling}")

    def handle(self, name: str) -> bool:
        s = self.structs.get(name)
        return bool(s) and s.repr == "transparent" and [t for _, t in s.fields] == [Type("u64")]

    def not_a_handle_of(self, name: str, c, verb: str):
        if c.kind == T.RECORD and c.get_size() == 8 and len(list(c.get_fields())) == 1:
            raise Unknown(f"{name} is a handle, C {verb} a struct of one member")

    def placeholder(self, name: str) -> bool:
        """An opaque struct: only good behind a pointer."""
        s = self.structs.get(name)
        return bool(s) and s.repr == "C" and [(norm(f), t) for f, t in s.fields] == [("opaque", Type("u8"))]

    def stands_for(self, name: str, c):
        """A handle or opaque struct says which C record it is only by its name and its uses."""
        named, c = self.named(name), self.record(c)
        if named and c not in named:
            raise Suspect(f"{name} is named like {named[0].spelling}, and C has {c.spelling} here")
        uses = self.uses.setdefault(name, [])
        if c not in uses:
            uses.append(c)
        if len(uses) > 1:
            raise Suspect(f"{name} stands for {' and for '.join(sorted(u.spelling for u in uses))}")

    # Values: scalars and pointers, as arguments, results and struct members

    def only_member(self, b: Type, c):
        """C passes a struct with one integer, such as the cookies of xcb, like the integer."""
        fields = list(c.get_fields()) if c.kind == T.RECORD and b.name in SCALARS and not self.strict else []
        member = fields[0].type.get_canonical() if len(fields) == 1 and not fields[0].is_bitfield() else c
        whole = member != c and member.get_size() == c.get_size()
        if not whole or integer(member) not in ("i32", "u32", "i64", "u64", "long", "ulong"):
            return c
        self.notes.append(f"{c.spelling} is passed as its only member")
        return member

    def value(self, b: Type, c, bytes_ok: bool = False, to_c: bool = False, returned: bool = False):
        """`to_c`: Blood hands the value to C, and does not get it from C."""
        optional = b.name == "Option" and len(b.args) == 1
        if optional:
            b = b.args[0]
            if not (returned and b == Type("str")) and b.name not in (*POINTERS, "CStr") and not self.handle(b.name):
                raise Unknown(f"Option<{text(b)}> has no C equivalent")
        c = self.only_member(b, c.get_canonical())
        if c.kind in FOREIGN:
            raise Unknown(f"C type {c.spelling}")
        pointer = c.kind in C_POINTERS
        pointee = c.get_pointee().get_canonical() if pointer else None
        const = pointer and const_target(c.get_pointee())
        differ = Wrong(f"Blood has {text(b)}, C has {c.spelling}")
        if self.handle(b.name):
            if optional and not self.structs[b.name].private:
                error = Unknown if pointer and pointee.kind in (T.VOID, T.POINTER) else Wrong
                raise error(f"Blood passes the address of a {b.name} in an Option, unless its field is `priv`")
            if pointer:
                if pointee.kind == T.RECORD:
                    self.stands_for(b.name, pointee)
                self.notes.append(f"{b.name} does not say what {c.spelling} points to")
                return
            self.not_a_handle_of(b.name, c, "has")
            number = c.get_declaration().enum_type.get_canonical() if c.kind == T.ENUM else c
            if INTS.get(number.kind) not in ("i64", "u64", "long", "ulong"):
                raise differ
            return
        if b.name == "CStr":
            if pointer and pointee.kind == T.VOID:
                raise Unknown(f"C takes {c.spelling}: nothing says it holds a string")
            if not pointer or (pointee.kind not in BYTES and integer(pointee) != "u8"):
                raise differ
        elif optional and returned and b == Type("str"):
            if not pointer or pointee.kind not in CHARS:
                raise Wrong(f"Blood has Option<str>, C has {c.spelling}")
            return
        elif b.name in ("Ptr", "MutPtr") and len(b.args) == 1:
            if not pointer:
                raise differ
            self.target(b.args[0], c.get_pointee(), to_c=to_c)
        elif b.name == "CFn" and len(b.args) == 1 and b.args[0].name == "fn":
            if not pointer:
                raise differ
            self.function_pointer(b, pointee, to_c=to_c)
        elif b.name in SCALARS:
            kind, size, signed = SCALARS[b.name]
            if b.name == "u64" and pointer:
                self.notes.append(f"u64 does not say what {c.spelling} points to")
                return
            if b.name in ("i64", "CLong") and pointer:  # the same register, but no pointer is signed
                raise Unknown(f"Blood has {text(b)} for the pointer {c.spelling}")
            if c.kind == T.ENUM:
                if c.get_size() < 0:
                    raise Unknown(f"{c.spelling} is declared without its values")
                children = c.get_declaration().get_children()
                number = INTS.get(c.get_declaration().enum_type.get_canonical().kind)
                if not number:  # `enum e : char16_t` in C++
                    raise Unknown(f"C type {c.spelling}")
                if b.name == number == "bool":
                    return
                values = [e.enum_value for e in children if comments.kind(e) == K.ENUM_CONSTANT_DECL]
                if not C_SCALARS[number][2]:  # libclang gives 200 as -56 behind a typedef such as `uint8_t`
                    values = [v % (1 << 8 * c.get_size()) for v in values]
                low = -(1 << 8 * size - 1) if signed else 0
                fits = all(low <= v < low + (1 << 8 * size) for v in values)
                if not values:  # `enum class id : unsigned {}`: only the type tells the sign
                    fits = signed == C_SCALARS[number][2]
                    if (b.name, number) == ("i32", "u32") and not c.get_declaration().is_scoped_enum():
                        raise Unknown(f"{c.spelling} has no values")  # `enum id {}`, where clang picks `unsigned`
                if kind != "int" or size != c.get_size() or not fits:
                    raise differ
                return
            theirs = C_SCALARS.get(integer(c))
            if not theirs:
                raise differ if pointer or c.kind == T.RECORD else Unknown(f"C type {c.spelling}")
            if (kind, size, signed) != theirs and not (bytes_ok and c.kind in CHARS and b.name in ("i8", "u8")):
                raise differ
        elif b.name in self.enums:
            self.compare_enum(self.enums[b.name], c)
            return
        else:
            self.declared(b)
            raise Unknown(f"type {text(b)}")
        writable = pointer and pointee.kind not in FUNCTION_TYPES  # code is never written
        if to_c and writable and not const and b.name in ("Ptr", "CStr"):
            raise read_only_loan(c, "a CStr may be static" if b.name == "CStr" else "a Ptr is read-only")
        if not to_c and const and b.name == "MutPtr":
            raise Suspect(f"C has {c.spelling}, const, and Blood could write through a MutPtr")

    def element(self, b: Type, c, bytes_ok: bool = True, to_c: bool = False):
        """A value in memory, where Blood uses 16 bytes for a CStr or an Option."""
        if b.name in ("CStr", "Option"):
            hint = ": use Ptr<i8>" if b.name == "CStr" else ""
            raise Wrong(f"{text(b)} takes {self.layout_of(b)[0]} bytes, C's {c.spelling} takes {c.get_size()}{hint}")
        self.value(b, c, bytes_ok, to_c)

    def target(self, b: Type, c, in_array: bool = False, to_c: bool = False):
        """What a raw pointer points to."""
        c = c.get_canonical()
        if c.kind == T.VOID:
            self.declared(b)
            if b.name == "CStr":
                raise Unknown(f"C's {c.spelling} does not describe the {self.layout_of(b)[0]}-byte {text(b)} pointee")
            return
        if b.name == "CStr":
            self.element(b, c)
        if b == Type("()") or (b in UNTYPED and c.kind not in BYTES):
            # an untyped pointer: Blood cannot read it without std.Unsafe
            self.notes.append(f"{text(b)} does not say that the pointer is to {c.spelling}")
        elif c.kind == T.RECORD:
            self.declared(b)
            if b.name not in self.structs:
                raise Wrong(f"Blood points to {text(b)}, C to {c.spelling}")
            if self.placeholder(b.name):
                self.stands_for(b.name, c)
            else:
                self.same_struct(b.name, c, by_pointer=to_c and not in_array)
        elif c.kind in FUNCTION_TYPES:
            raise Unknown("pointer to a function")
        elif c.kind == T.CONSTANTARRAY and b.name == "[]" and b.extra is not None:
            if b.extra != c.element_count:
                raise Wrong(f"Blood points to {text(b)}, C to {c.spelling}")
            self.target(b.args[0], c.element_type, in_array=True)
        else:
            self.element(b, c)

    def first(self, b: Type, c):
        """The first element of a global array."""
        if b.name != ("Ptr" if read_only(c) else "MutPtr") or len(b.args) != 1:
            raise Wrong(f"Blood has {text(b)}, C has {c.spelling}")
        self.target(b.args[0], innermost(c)[0], in_array=True)

    def function_pointer(self, b: Type, c, to_c: bool = True):
        c = c.get_canonical()
        if c.kind in (T.VOID, T.FUNCTIONNOPROTO):
            raise Unknown("C gives no prototype for this function pointer")
        if c.kind != T.FUNCTIONPROTO:
            raise Wrong(f"Blood has {text(b)}, C points to {c.spelling}")
        if CONVENTIONS.search(c.spelling):
            raise Unknown(f"C calls {c.spelling} in a way that Blood does not")
        self.callback(b.args[0], c, to_c=to_c)

    def callback(self, b: Type, c, to_c: bool = True):
        args = list(c.argument_types())
        if odd := [a for _, a in b.args if a.name in ("[]", "closure", "Ctx")]:
            raise Unknown(f"a callback with a {text(odd[0])} parameter")
        if b.args and not args and c.get_result().kind == T.VOID and not c.is_function_variadic():
            raise Unknown(f"C has {c.spelling}, which often stands for any function")
        if "++" in self.reader.language:
            as_in_c([c.get_result(), *args])
        if len(args) != len(b.args) and not (c.is_function_variadic() and len(args) < len(b.args)):
            raise Wrong(f"the callback takes {len(b.args)} arguments in Blood, {len(args)} in C")
        for (mode, a), t in zip(b.args, args, strict=False):
            if is_va_list(t):
                raise Unknown("a callback with a va_list parameter")
            record = self.only_member(a, t.get_canonical())
            if mode == "mut":  # our struct, where C passes a pointer
                self.declared(a)
                if a.name not in self.structs or self.handle(a.name):
                    raise Unknown(f"a callback with a mut {text(a)} parameter")
                pointee = record.get_pointee()
                if pointee.is_const_qualified():
                    raise Unknown(f"C passes {t.spelling}, const, and Blood may write to it")
                self.lend(a.name, mode, record, pointee.get_canonical(), False, to_c=False)
            elif record.kind == T.RECORD:
                self.declared(a)
                if self.handle(a.name):
                    self.not_a_handle_of(a.name, record, "passes")
                if mode != "move" or a.name not in self.structs:
                    raise Wrong(f"the callback takes {t.spelling} by value, Blood has {text(a)}")
                self.lend(a.name, mode, record, None, False)
            else:
                self.value(a, t)
        result = c.get_result().get_canonical()
        if (result.kind == T.VOID) != (b.extra in (None, Type("()"))):
            raise Wrong(f"the callback returns {result.spelling} in C")
        if result.kind != T.VOID:
            self.result(b.extra, result, to_c=to_c)
        if c.is_function_variadic():
            raise Suspect(f"C calls {c.spelling}, and Blood cannot write the `...`")

    def result(self, b: Type | None, c, to_c: bool = False):
        nothing = b in (None, Type("()"))
        c = c if nothing else self.only_member(b, c)
        if c.kind == T.VOID or nothing:
            if (c.kind == T.VOID) != nothing:
                raise Wrong(f"Blood returns {text(b) if b else 'nothing'}, C returns {c.spelling}")
        elif c.kind == T.RECORD:
            self.declared(b)
            if b.name not in self.structs or self.handle(b.name):
                if self.handle(b.name):
                    self.not_a_handle_of(b.name, c, "returns")
                raise Wrong(f"Blood returns {text(b)}, C returns {c.spelling} by value")
            self.lend(b.name, "move", c, None, False)
        else:
            self.value(b, c, to_c=to_c, returned=not to_c)

    # Structs

    def same_struct(self, name: str, c, *, by_pointer: bool = False):
        """`name` stands for the C record `c`, because a signature says so."""
        (self.pointer_uses if by_pointer else self.non_pointer_uses).add(name)
        c = self.record(c)
        chosen = [self.chosen[name]] if name in self.chosen else []
        own = self.named(name) + chosen
        if own and c not in own:  # another record has this name, so this is not what the struct describes
            raise Suspect(f"C takes {c.spelling} and Blood has {name}: a cast, which is not compared")
        uses = self.uses.setdefault(name, [])
        if c not in uses:
            uses.append(c)
        self.needed.append((name, c))
        for other in [*uses, *chosen]:
            if [f.spelling for f in other.get_fields()] != [f.spelling for f in c.get_fields()]:
                both = " and ".join(sorted((other.spelling, c.spelling)))
                raise Suspect(f"{name} stands for {both}, which have different fields")

    def settle(self):
        """Compare the structs in `needed` and those that they need, each once: they may point to each other."""
        todo, self.needed, seen, unknown = self.needed, [], set(), None
        for name, c in todo:  # it grows while we walk it
            key = (name, c.get_declaration().hash)  # two records may be spelled alike
            if key in seen:
                continue
            seen.add(key)
            if key not in self.compared:
                outer, self.notes, error = self.notes, [], None
                try:
                    if differences := self.compare(name, c):
                        error = Wrong(f"struct {name} differs from {c.spelling}: {differences[0]}")
                except (Unknown, ValueError, RecursionError) as e:
                    error = e if isinstance(e, Unknown) else Unknown(str(e))
                self.compared[key] = error, list(set(self.notes)), self.needed
                self.notes, self.needed = outer, []
            error, notes, more = self.compared[key]
            self.notes += notes
            todo += more
            if isinstance(error, Wrong):
                raise error
            unknown = unknown or error
        if unknown:
            raise unknown

    def unit(self, t: Type) -> bool:
        """A union or a struct with storage, which is compared as a whole."""
        s = self.structs.get(t.name)
        return bool(s) and (s.repr == UNION or (s.repr == "C" and any(storage(*x) for x in s.fields)))

    def nameless(self, field: str, t: Type) -> bool:  # a name that `generate` made up
        return bool(re.fullmatch(r"anon\d+", field)) and t.name in self.structs and not address(self.structs[t.name])

    def layout_of(self, t: Type, seen: tuple = ()) -> tuple[int, int, list]:
        """(size, alignment, [(offset, Blood type, path of names)]) of a repr(C) member."""
        if t.name == "[]" and t.extra is not None:
            size, align, leaves = self.layout_of(t.args[0], seen)
            inside = [(i * size + o, x, (str(i), *p)) for i in elements(t.extra) for o, x, p in leaves]
            return size * t.extra, align, inside
        if t.name in SCALARS:
            return SCALARS[t.name][1], SCALARS[t.name][1], [(0, t, ())]
        if t.name in self.enums:
            e = self.enums[t.name]
            if not e.problem and e.repr in SCALARS and SCALARS[e.repr][0] == "int":
                size = SCALARS[e.repr][1]
                return size, size, [(0, t, ())]
            raise Unknown(f"layout of {text(t)}" + (f": {e.problem}" if e.problem else ""))
        if t.name in (*POINTERS, "CStr") or self.handle(t.name):
            return 16 if t.name == "CStr" else 8, 8, [(0, t, ())]
        if t.name == "Option" and len(t.args) == 1:
            size, align, _ = self.layout_of(t.args[0], seen)
            return size + align, align, [(0, t, ())]
        s = self.structs.get(t.name)
        if address(s):  # a pointer, whose field C does not have
            return 8, 8, [(0, Type("u64"), ())]
        if not s or s.problem or s.repr not in ("C", UNION) or t.name in seen:
            raise Unknown(f"layout of {text(t)}" + (f": {s.problem}" if s and s.problem else ""))
        parts = [self.layout_of(member, (*seen, t.name)) for _, member in s.fields]
        where, size, align = layout.offsets([(size, align) for size, align, _ in parts], s.repr == UNION)
        leaves = [
            (offset + o, x, p if self.nameless(*member) else (member[0], *p))
            for offset, member, (*_, inner) in zip(where, s.fields, parts, strict=True)
            for o, x, p in inner
        ]
        return size, align, [(0, t, ())] if self.unit(t) else leaves

    def members(self, t, base: int = 0, array: bool = False, path: tuple = (), top: bool = True):
        """(offset, type, inside an array, path) of every scalar, pointer or unit in a C type."""
        t = t.get_canonical()
        if t.kind == T.CONSTANTARRAY:
            for i in elements(t.element_count):
                at = base + i * t.element_type.get_size()
                yield from self.members(t.element_type, at, True, (*path, str(i)), False)
        elif t.kind == T.INCOMPLETEARRAY:
            raise Unknown("flexible array member")
        elif t.kind == T.RECORD and (top or not (is_union(t) or self.packs(t))):
            own = {f.hash for f, *_ in layout.members(t, False)}  # `generate` joined the rest to `t`
            for f in t.get_fields():
                if f.is_bitfield():
                    if not f.spelling:  # only padding
                        continue
                    raise Unknown("bit-field member")
                name = () if anonymous(f.type) else (f.spelling,)
                at = base + f.get_field_offsetof() // 8
                yield from self.members(f.type, at, array, (*path, *name), f.hash not in own)
        else:
            yield base, t, array, path

    def generated(self, c):
        """The struct that `generate` makes for a C record, or None."""
        if c.get_declaration().spelling in self.homonyms:  # the model knows records by their bare names
            return None
        try:
            return self.reader.lib.structs.get(self.reader.record(c, ("anon", "c"), []))
        except Skip:
            return None

    def packs(self, c) -> bool:
        """Whether `generate` gives this C struct storage, so that it is compared as a whole."""
        bits = any(f.is_bitfield() and f.spelling for f in c.get_fields())
        return bits or bool((s := self.generated(c)) and any(isinstance(t, Storage) for _, t in s.fields))

    def blood_names(self, t: Type, seen: tuple = ()) -> set[str]:
        if t.name == "[]":
            return self.blood_names(t.args[0], seen)
        s = self.structs.get(t.name)
        if not s or address(s) or t.name in seen:
            return set()
        inner = (self.blood_names(x, (*seen, t.name)) for _, x in s.fields)
        read = re.findall(rf"\0fn\0(?:r#)?{source.last(s.name)}\.(?:r#)?(\w+)\0\(\0s\0", self.tokens)  # by accessors
        return {*read, *(x[0] for x in s.fields if not (storage(*x) or self.nameless(*x)))}.union(*inner)

    def compare_leaves(self, ours: list, theirs: list) -> list[str]:
        differences = []
        order = moved(  # only its names tell apart one nameless union of C from another
            [
                (path, self.blood_names(b) if b.name in self.structs and self.structs[b.name].repr == UNION else ())
                for _, b, path in ours
            ],
            [(path, c_names(t) if is_union(t) else ()) for _, t, _, path in theirs],
        )
        if order and not self.strict:  # the layout tests of `verify` compare every member by its name
            differences.append(f"fields in another order: {', '.join(order)}")
        unknown = None
        for (offset, b, _), (at, t, array, _) in zip(ours, theirs, strict=True):
            if offset != at:
                differences.append(f"{text(b)} at byte {offset} in Blood, {t.spelling} at byte {at} in C")
                break
            try:
                if self.unit(b) and t.kind == T.RECORD:
                    differences += [f"byte {at}: {d}" for d in self.compare(b.name, t)]
                elif self.unit(b) or t.kind == T.RECORD:
                    raise Unknown(f"Blood has {text(b)}, C has {t.spelling}")
                else:
                    self.element(b, t, bytes_ok=array)
            except Wrong as e:
                differences.append(f"byte {at}: {e}")
            except Unknown as e:
                unknown = e
        if unknown and not differences:
            raise unknown
        return differences

    def opaque_blob(self, s: source.Struct, c) -> bool:
        """An @repr(C) struct of integer arrays that names no C member (used as an opaque buffer)."""
        if s.repr != "C" or not s.fields or any(storage(*x) for x in s.fields):
            return False
        for _, t in s.fields:
            if t.name != "[]" or t.extra is None or t.extra <= 0:
                return False
            elem = t.args[0]
            while elem.name == "[]" and elem.extra is not None and elem.extra > 0:
                elem = elem.args[0]
            if elem.name not in SCALARS or SCALARS[elem.name][0] != "int":
                return False
        theirs = {norm(n) for n in c_names(c) if n and not PADDING.fullmatch(n)}
        return not any(norm(f) in theirs for f, _ in s.fields)

    def only_by_pointer(self, name: str) -> bool:
        return name in self.pointer_uses and name not in self.non_pointer_uses and name not in self.embedded

    def compare(self, name: str, c) -> list[str]:
        """Differences between a Blood struct and a C record."""
        if c.get_declaration().get_definition() is None:
            raise Unknown(f"{c.spelling} is opaque: the header does not give its layout")
        s = self.structs[name]
        if s.problem:
            raise Unknown(s.problem)
        if s.repr not in ("C", UNION):
            raise Unknown(f"{name} is not @repr(C)")
        if not self.strict and self.only_by_pointer(name) and self.opaque_blob(s, c):
            size, align, _ = self.layout_of(Type(name))
            c_size, c_align = c.get_size(), c.get_align()
            if c_size > 0 and c_align > 0 and size >= c_size and align >= c_align:
                self.notes.append(
                    f"{name} is an opaque buffer (size {size} align {align} for {c.spelling}, "
                    f"size {c_size} align {c_align}): its members were not compared"
                )
                return []
        union = s.repr == UNION
        if is_union(c) != union:
            if not union and self.layout_of(Type(name))[:2] == (c.get_size(), c.get_align()):
                raise Unknown(f"{c.spelling} is a union in C: what {name} holds is not compared")
            return [f"one of {c.spelling} and {name} is a union, and the other is not"]
        size, align, ours = self.layout_of(Type(name))
        differences = []
        stricter = size == c.get_size() and align > c.get_align()  # as for a packed C struct
        if (size, align) != (c.get_size(), c.get_align()) and not stricter:
            differences.append(f"size {size} align {align} in Blood, size {c.get_size()} align {c.get_align()} in C")
        if union:
            return differences or self.compare_union(s, c)
        if any(storage(*x) for x in s.fields):
            expected = self.generated(c)
            if expected and any(isinstance(t, Storage) for _, t in expected.fields):
                return differences or self.compare_stored(s, expected)
        theirs = list(self.members(c))
        if stricter:
            if len(ours) == len(theirs) and (differences := self.compare_leaves(ours, theirs)):
                return differences
            raise Unknown(f"align {align} in Blood, {c.get_align()} in C")
        if len(ours) != len(theirs):
            count = f"{len(ours)} values in Blood, {len(theirs)} in C"
            if differences:
                return [*differences, count]
            raise Unknown(f"same size, but {count}: padding or a blob cannot be compared one to one")
        return differences + self.compare_leaves(ours, theirs)

    def compare_union(self, s: source.Struct, c) -> list[str]:
        """Member by member, in order. The members of a nameless union inside join them, as in Blood."""
        try:
            fields = [f for f, *_ in layout.members(c, True)]
        except Skip as e:
            raise Unknown(str(e)) from e
        if len(fields) != len(s.fields):
            raise Unknown(f"{len(s.fields)} members in Blood, {len(fields)} in the C union")
        mine = [norm(f) for f, _ in s.fields]
        cs = ["" if anonymous(f.type) else norm(f.spelling) for f in fields]
        if any(name != other and other and name in cs for name, other in zip(mine, cs, strict=True)):
            raise Unknown("union members in another order, which is not compared")
        differences = []
        for (field, t), f in zip(s.fields, fields, strict=True):
            size, _, ours = self.layout_of(t)
            record = f.type.get_canonical()
            theirs = list(self.members(record, top=False))
            if self.unit(t) != (len(theirs) == 1 and theirs[0][1].kind == T.RECORD):
                raise Unknown(f"union member {field} is {text(t)} in Blood, {record.spelling} in C")
            if size != record.get_size() or len(ours) != len(theirs):
                differences.append(f"member {field}: {text(t)} in Blood, {record.spelling} in C")
            else:
                differences += [f"member {field}: {d}" for d in self.compare_leaves(ours, theirs)]
        return differences

    def compare_stored(self, s: source.Struct, expected) -> list[str]:
        """Bit-fields live in accessor functions, so those must be the generated ones, token by token."""
        if [(f, blood.type_text(t)) for f, t in expected.fields] != [(f, text(t)) for f, t in s.fields]:
            raise Unknown(f"the fields are not the ones `generate` makes for {expected.c_name}")
        words = {f: 8 * t.unit for f, t in expected.fields if isinstance(t, Storage)}
        code = [blood.accessor(blood.ident(source.last(s.name)), m, words[m.storage]) for m in expected.members]
        for w in sorted({words[m.storage] for m in expected.members}):
            helpers = blood.BITS.format(w=w)
            code.append(helpers.replace(".to_u64()", "") if w == 64 else helpers)
        for snippet in code:
            items = source.Tokens(snippet).items
            found = self.tokens.count("\0".join(["", *items, ""]))
            # A helper of the same name, in any namespace, must be the same function.
            named = self.tokens.count("\0".join(["", *items[:2], ""])) if items[0] == "fn" else found
            if not found or named != found:
                raise Unknown("its bit-field accessors are not the ones that `generate` makes")
        return []

    # Functions

    def attempt(self, where: str, check, wrong: list, unknown: list):
        self.needed = []
        for step in (check, self.settle):
            try:
                step()
            except Wrong as e:
                wrong.append(f"{where}: {e}")
            except (Unknown, ValueError) as e:  # ValueError: libclang cannot name a type
                (wrong if self.strict and isinstance(e, Suspect) else unknown).append(f"{where}: {e}")

    def lend(self, name: str, mode: str, c, pointee, const: bool, to_c: bool = True):
        """`s: S` is `const S *`, `mut s: S` is `S *`, `move s: S` is `S`."""
        if mode == "move":
            self.non_pointer_uses.add(name)
            if c.kind != T.RECORD:
                raise Wrong(f"Blood passes {name} by value, C takes {c.spelling}")
            # Blood and clang may pass a union or a bit-field struct in other registers.
            if any(f.is_bitfield() or f.type.get_canonical().kind != T.INT for f in c.get_fields()):
                s = self.generated(c)
                if not s or has_storage(self.reader.lib.structs, Record(s.name)):
                    raise Unknown(f"{c.spelling} by value: a union or bit-fields that are not safe to pass")
            return self.same_struct(name, c, by_pointer=False)
        kind = None if pointee is None else pointee.kind
        if kind == T.VOID:  # your own struct where C takes `void *`
            if mode != "mut" and not const:
                raise read_only_loan(c)
            self.layout_of(Type(name))  # Blood only passes a flat `@repr(C)` struct
            self.ours.add(name)
            self.notes.append(f"{name} goes to a {c.spelling}: its members were not compared")
            return
        if kind != T.RECORD:
            # A pointer to a number can be a cast, as in `setsockopt`.
            if kind is not None and self.layout_of(Type(name))[0] >= pointee.get_size():
                raise Unknown(f"Blood passes a pointer to {name}, C takes {c.spelling}: they are not compared")
            raise Wrong(f"Blood passes a pointer to {name}, C takes {c.spelling}")
        single_pointer = c.kind in C_POINTERS or (c.kind == T.CONSTANTARRAY and c.element_count == 1)
        self.same_struct(name, pointee, by_pointer=to_c and single_pointer)
        if mode != "mut" and not const:
            raise read_only_loan(c)

    def parameter(self, p: source.Param, args: list):
        """Compare one Blood parameter with the C arguments that start where it does."""
        b, declared = p.type, args[0]
        c = declared.get_canonical()
        if is_va_list(declared):
            raise Unknown("va_list")
        if c.kind in FOREIGN:
            raise Unknown(f"C type {c.spelling}")
        pointee = c.get_pointee().get_canonical() if c.kind in C_POINTERS else None
        if c.kind in ARRAY_TYPES:
            pointee = c.element_type.get_canonical()
        elif c.kind in FUNCTION_TYPES:  # `int f(int g(int))` is a pointer too
            pointee = c
        const = pointee is not None and (const_target(pointee) or (c.kind in ARRAY_TYPES and read_only(declared)))
        inner = option(b)
        if inner.name == "[]" and inner.extra is None:
            if pointee is None:
                raise Wrong(f"Blood passes a slice, C takes {c.spelling}")
            element = inner.args[0]
            if pointee.kind == T.VOID:
                if element not in UNTYPED:
                    raise Unknown(f"C takes {c.spelling}: nothing says it holds {text(element)}")
            elif pointee.kind == T.RECORD:
                self.declared(element)
                if element.name in (*SCALARS, "[]"):  # a buffer that holds the struct, or an iovec
                    raise Unknown(f"C takes {c.spelling}, and {text(element)} elements do not say what it holds")
                if element.name not in self.structs:
                    raise Wrong(f"Blood passes {text(element)} elements, C takes {c.spelling}")
                self.same_struct(element.name, pointee, by_pointer=False)
            else:
                self.element(element, pointee, to_c=p.mode != "mut")
            if not p.flat:
                if b.name == "Option":
                    raise Unknown("Option of a slice without @ptr")
                length = args[1].get_canonical() if len(args) > 1 else None
                if not length or INTS.get(length.kind) not in ("ulong", "u64"):
                    raise Wrong(f"{p.name}: {text(b)} passes a pointer and a size_t, and C has no size_t after it")
            if p.mode != "mut" and not const:
                raise read_only_loan(c)
            return
        if p.flat:
            raise Unknown("@ptr on something that is not a slice")
        self.declared(inner)
        pointers = is_union(c) and all(f.type.get_canonical().kind == T.POINTER for f in c.get_fields())
        if pointers and not self.unit(inner):  # a transparent union
            raise Unknown(f"C takes {c.spelling}, a union of pointers")
        s = self.structs.get(inner.name)
        if s and s.repr == "transparent" and not self.handle(s.name):
            raise Unknown(f"{inner.name} is a transparent struct that is not a u64 handle")
        struct = s is not None and not self.handle(s.name)
        by_value_address = address(s) and c.kind in C_POINTERS
        if p.mode == "move" and (by_value_address or inner.name in SCALARS):
            raise Unknown(f"Blood does not move a {text(inner)} to {c.spelling}")
        passable = struct and p.mode != "move" or inner.name in (*POINTERS, "CStr") or self.handle(inner.name)
        if inner is not b and not passable:
            raise Unknown(f"Blood does not pass {text(b)} to C")
        if c.kind == T.CONSTANTARRAY and c.element_count > 1 and (struct or p.mode == "mut"):
            if struct and self.layout_of(inner)[0] == c.get_size():
                raise Unknown(f"C takes {c.spelling}, which is not compared with {inner.name}")
            raise Wrong(f"Blood passes one {text(inner)}, C takes {c.spelling}")
        if struct:
            self.lend(inner.name, p.mode, c, pointee, const)
        elif p.mode == "mut":
            if pointee is None or pointee.kind == T.RECORD:
                raise Wrong(f"Blood passes a pointer to {text(b)}, C takes {c.spelling}")
            if pointee.kind == T.VOID:
                raise Unknown(f"Blood passes a pointer to {text(b)}, C takes {c.spelling}")
            self.value(inner, pointee)
        elif c.kind in ARRAY_TYPES:
            # Such as `int sizes[4]`: a pointer to the first element, but the header may promise more.
            pointer = inner.name in ("Ptr", "MutPtr") and len(inner.args) == 1
            if not (self.strict or pointee.kind == T.CONSTANTARRAY) or not pointer:
                raise Unknown(f"C array parameter {c.spelling}")
            self.target(inner.args[0], c.element_type, in_array=True)
            if (inner.name == "MutPtr") == const:
                raise Suspect(f"C takes {c.spelling}, and Blood has {text(b)}")
        elif c.kind in FUNCTION_TYPES:
            if inner.name != "CFn" or len(inner.args) != 1 or inner.args[0].name != "fn":
                raise Wrong(f"Blood has {text(b)}, C has {c.spelling}")
            self.function_pointer(inner, c)
        else:
            self.value(b, declared, to_c=True)

    def unstated(self, p: source.Param):
        """What follows `...`, where C says nothing, and Blood passes only pointers, `f64` and wide integers."""
        inner = option(p.type)
        handle = p.mode != "mut" and self.handle(inner.name)
        private = handle and self.structs[inner.name].private  # else it is refused, or passed by address in an Option
        pointer = inner.name in (*POINTERS, "CStr") or private
        refused = Suspect(f"Blood does not pass {p.mode} {text(p.type)} after `...`".replace("  ", " "))
        number = p.type is not inner and inner.name in SCALARS  # in an Option
        number |= handle and not private
        if p.flat != (inner.name == "[]") or inner.extra is not None or number or (p.mode == "move" and not pointer):
            raise refused
        if p.flat and inner.args[0].name in ("CStr", "Option"):
            raise Unknown(f"{text(inner.args[0])} elements take {self.layout_of(inner.args[0])[0]} bytes, unlike in C")
        if p.flat or p.mode == "mut" or (inner.name in self.structs and not pointer):  # the address of a value
            self.layout_of(inner.args[0] if p.flat else inner)
        elif p.type.name == "f32" or SCALARS.get(p.type.name, ("", 4))[1] < 4:
            raise Wrong(f"C promotes what follows `...`, and never gets {p.type.name} there")
        elif p.type.name not in SCALARS and not pointer:
            self.declared(inner)
            raise refused

    def function(self, f: source.Function) -> tuple[list[str], list[str]]:
        """(differences, reasons why a part could not be compared)"""
        self.notes = []
        key = source.last(f.name), f.symbol
        c = self.renamed.get(key[0], {}).get(f.symbol)
        if c is None:  # not bound by the name of an alias, as `int f_d(double) __asm__("f")`
            c = self.functions.get(f.symbol)
            key = c is not None and c.spelling == f.symbol, f.symbol
        why = f.problem
        if not why and c is None:
            why = f"the header declares no function with the symbol {f.symbol}"
            known = [x for x in self.functions if x]  # on macOS, a symbol without the `_` has no name in Blood
            if other := self.renamed.get(f.symbol):
                why += f"; C calls {' and '.join(sorted(map(str, other)))} instead"
            elif f.symbol in self.variables:
                why += ": it is a variable"
            elif f.symbol in self.macros:
                why += ": it is a macro"
            elif matches := difflib.get_close_matches(f.symbol, known, n=1, cutoff=0.75):
                why += f"; did you mean {matches[0]}?"
        elif not why and key in self.clashing and not self.strict:
            why = f"the header declares {f.symbol} with different types: which one C means is not told"
        elif not why and c.availability == cindex.AvailabilityKind.NOT_AVAILABLE:  # or `= delete`
            why = "unavailable: C refuses to call it"
        elif not why and cindex.conf.lib.clang_getCursorVisibility(c) == 1:
            why = "hidden symbol: the library does not export it"
        elif not why and c.type.kind != T.FUNCTIONPROTO:
            why = "C declares it without a prototype"
        elif not why and (convention := CONVENTIONS.search(c.type.get_canonical().spelling)):
            why = f"C uses the {convention[1]} calling convention, and Blood does not"
        if why:
            return [], [why]
        try:
            args = list(c.type.argument_types())
        except ValueError as e:  # a type that this libclang does not know, as in `_Float16`
            return [], [f"libclang cannot read a parameter: {e}"]
        wrong, unknown = [], []
        if "++" in self.reader.language:
            try:
                as_in_c([c.result_type, *args])
            except Unknown as e:
                return [], [str(e)]
        if closures := [p.name for p in f.params if p.type.name in ("closure", "Ctx")]:
            unknown.append(f"{', '.join(closures)}: a Blood closure or its context, which is not compared")

        theirs, at, fixed = [norm(n) for n in self.parameters.get(f.symbol, [])], 0, None
        floats = False
        for i, p in enumerate(f.params):
            fixed = at if i == f.fixed else fixed
            # On arm64, a double is in the same register with and without `...`, but not a float.
            lost = ("f32",) if target.arm() else ("f32", "f64")
            floats = floats or at >= len(args) and p.mode != "mut" and p.type.name in lost
            if at < len(args) and p.name not in closures:
                self.attempt(p.name, lambda p=p, rest=args[at:]: self.parameter(p, rest), wrong, unknown)
            elif fixed is not None and p.name not in closures:
                self.attempt(p.name, partial(self.unstated, p), wrong, unknown)
            name = norm(p.name)
            if at < len(theirs) and name != theirs[at] and theirs.count(name) == 1 and theirs.index(name) < len(args):
                unknown.append(f"{p.name}: C gives this name to another parameter, are they swapped?")
            # A slice without @ptr is two C arguments, read from the declaration so that one error shifts no other.
            t = option(p.type)
            at += 2 if t.name == "[]" and t.extra is None and not p.flat else 1
        variadic = c.type.is_function_variadic()
        if fixed is not None and not variadic:
            wrong.append("Blood has `...`, C does not")
        elif fixed not in (None, len(args)):
            wrong.append(f"Blood has `...` after {fixed} arguments, C after {len(args)}")
        elif at != len(args) and not (variadic and at > len(args)):
            wrong.append(f"Blood passes {at} arguments, C takes {len(args)}")
        kept = c.result_type.get_canonical()
        # A struct may come through a pointer that Blood would not pass, and a `long double` stays on the stack of the
        # x87. Any other result is in a register: no harm.
        matters = kept.kind in (T.VOID, T.RECORD, T.LONGDOUBLE, T.COMPLEX)
        ignored = f.result in (None, Type("()")) and not self.strict and not matters
        if ignored:
            self.notes.append(f"the result, {c.result_type.spelling}, is ignored")
        else:
            self.attempt("result", lambda: self.result(f.result, kept), wrong, unknown)
        if variadic and at > len(args):
            if fixed is None:  # C looks on the stack there, and everywhere it must be told that there are floats
                missing = f"write `...` before argument {len(args) + 1}: C may get a wrong value "
                missing += "for a float" if floats else "on arm64 macOS"
                (wrong if floats or target.apple() and target.arm() else unknown).append(missing)
            elif not args:
                unknown.append("Blood does not call a function with nothing before `...`")
            else:
                self.notes.append("C does not say what follows `...`")
        if f.fails:
            unknown.append("fails: the header does not say that a negative result sets errno")
        if self.strict:  # a wrapper calls what no library has
            return wrong, unknown
        if c.linkage == cindex.LinkageKind.INTERNAL:  # also if only an earlier declaration says `static`
            wrong.append("static in the header: no library has this symbol")
        elif c.get_definition() and not self.compiled(c.get_definition()):
            unknown.append("inline or defined in the header: it may not be in the library")
        return wrong, unknown

    def compiled(self, definition) -> bool:
        """Whether the user gave the source file of the function, and not a header."""
        inline = cindex.conf.lib.clang_Cursor_isFunctionInlined(definition)
        source_file = pathlib.Path(self.reader.header).suffix.lower() in SOURCES
        return source_file and not inline and definition.location.file.name == self.reader.header

    # Report

    def candidates(self, name: str) -> tuple[list, str]:
        if name in self.chosen:
            return [self.chosen[name]], "--struct"
        if name in self.uses:
            return self.uses[name], "use in signatures"
        ours = norm(source.last(name)).removeprefix("raw")
        ways = (
            ("same name", [t for n, t in self.records if n == name]),
            ("similar name", [t for n, t in self.records if norm(n) == ours]),
            ("end of the name", [t for n, t in self.records if len(ours) > 3 and norm(n).endswith(ours)]),
        )
        how, found = next((way for way in ways if way[1]), ways[-1])
        return [t for i, t in enumerate(found) if t not in found[:i]], how

    def enum(self, e: source.Enum) -> tuple[str, dict]:
        entry = {"enum": e.name}
        c = self.chosen_enums.get(e.name)
        if c is None:
            return "unchecked", {**entry, "why": f"no C enum chosen: pass --struct {e.name}=NAME"}
        entry |= {"c": c.spelling, "matched_by": "--struct"}
        try:
            self.compare_enum(e, c)
        except (Unknown, ValueError) as exc:
            return "unchecked", {**entry, "why": str(exc)}
        except Wrong as exc:
            return "incorrect", {**entry, "differences": [str(exc)]}
        return "correct", entry

    def struct(self, s: source.Struct) -> tuple[str, dict]:
        entry = {"struct": s.name}
        if self.placeholder(s.name):
            return "unchecked", {**entry, "why": "an opaque placeholder has no fields to compare"}
        found, how = self.candidates(s.name)
        if not found or (len(found) != 1 and how != "use in signatures"):
            why = "no C struct with a matching name" if not found else "more than one C struct could be this one"
            return "unchecked", {**entry, "why": f"{why}: pass --struct {s.name}=NAME"}
        entry |= {"c": " and ".join(sorted(c.spelling for c in found)), "matched_by": how}
        self.notes = []
        try:
            for c in found:
                self.needed = [(s.name, c)]
                self.settle()
            if how == "end of the name":
                theirs = [norm(p[-1]) for *_, p in self.members(found[0]) if p]
                if [norm(p[-1]) for *_, p in self.layout_of(Type(s.name))[2] if p] != theirs:
                    raise Unknown("the pair is a guess and the field names differ. Confirm it with --struct")
        except (Unknown, ValueError) as e:
            return "unchecked", {**entry, "why": str(e)}
        except Wrong as e:
            if how in ("similar name", "end of the name"):
                why = f"differs, but the pair is a guess: {e}. Confirm it with --struct"
                return "unchecked", {**entry, "why": why}
            return "incorrect", {**entry, "differences": [str(e)]}
        return "correct", entry | stated(self.notes)


def contradictions(reader: Reader, lib, text: str) -> list[str]:
    """What the declarations of a generated file say that the header, read a second way, does not."""
    functions, structs, enums = source.read([text])
    pairs = {blood: c if typedef else f"struct {c}" for (typedef, c), blood in reader.named.items()}
    checker = Checker(reader, structs, pairs, source.Tokens(text).items, strict=True, enums=enums)
    wrappers = {f.symbol: f for f in lib.functions if f.body}
    declared = {c.spelling: c for c in reader.top if c.kind in (K.FUNCTION_DECL, K.VAR_DECL)}
    wrong = []
    for f in functions:
        w = wrappers.get(f.symbol)
        if w and w.variable:  # a getter or setter
            t = declared[w.variable].type if f.params else declared[w.variable].type.get_canonical()
            if t.kind in ARRAY_TYPES and not f.params:
                checker.attempt(f.name, partial(checker.first, f.result, declared[w.variable].type), wrong, [])
                continue
            step, given = (checker.parameter, [f.params[0], [t]]) if f.params else (checker.result, [f.result, t])
            checker.attempt(f.name, partial(step, *given), wrong, [])
            continue
        if w:
            checker.functions[f.symbol] = declared[w.name]
        wrong += [f"{f.name}: {why}" for why in checker.function(f)[0]]
    for name, s in structs.items():
        if name in checker.chosen:
            kind, entry = checker.struct(s)
            if kind == "incorrect":
                wrong.append(f"struct {name}: {entry['differences'][0]}")
    return wrong


def same_value(ours: source.Constant, theirs) -> bool:
    value, other = ours.value, number(theirs)
    if theirs.kind == "string":
        return isinstance(value, str) and value.encode(errors="surrogatepass") == other
    if isinstance(value, float) and isinstance(other, float):  # bit by bit: 0.1 is not 0.1f
        return struct.pack("d", value) == struct.pack("d", other)
    if not (isinstance(value, int) and isinstance(other, int)):
        return value == other
    # `#define ALL 0xFFFFFFFF` is -1 in an i32.
    bits = 8 * SCALARS[ours.type][1] if ours.type in SCALARS else 64
    fits = -(1 << bits - 1) <= other < 1 << bits
    return value == other or fits and (value - other) % (1 << bits) == 0


def close(ours: source.Constant, theirs) -> bool:
    """A float written with fewer digits, or computed with another precision."""
    value, other = ours.value, number(theirs)
    return isinstance(value, float) and not isinstance(other, bytes) and math.isclose(value, other, rel_tol=1e-6)


def number(c) -> int | float | bytes:
    """The value of a C constant, which has the bits of a float."""
    if c.kind not in ("f32", "f64"):
        return c.value
    size = "f" if c.kind == "f32" else "d"
    return struct.unpack(size, c.value.to_bytes(struct.calcsize(size), "little"))[0]


def constants(reader: Reader, ours: list[source.Constant]):
    """(constant, kind, more of its entry) of each that has the name of a macro or an enumerator."""
    wanted, theirs = dict.fromkeys(c.name for c in ours), {}  # in the order of the files, so that runs agree
    cpp = "++" in reader.language
    if not wanted:
        return
    for c in reader.top:
        macro = c.kind == K.MACRO_DEFINITION and c.spelling in wanted and c.location.file
        if macro and not cindex.conf.lib.clang_Cursor_isMacroFunctionLike(c) and len(list(c.get_tokens())) > 1:
            theirs[c.spelling] = c
    if cpp:
        theirs, exprs, rejected = cpp_names(reader, wanted, theirs)
    else:
        for e in (e for c in reader.enums(reader.tu.cursor) for e in c.get_children()):
            if e.spelling in wanted:
                theirs.setdefault(e.spelling, e)
    names = [n for n in dict.fromkeys(c.name for c in ours) if n in theirs]
    if not names:
        return
    if cpp:
        got = evaluate_cpp(reader, list(dict.fromkeys(exprs.values())))
        found = [replace(got[x], name=n) for n, x in exprs.items() if x in got]
        rejected |= {n: "not a number or a string that C++ can compute" for n, x in exprs.items() if x not in got}
    else:
        cflags = [*reader.cflags, *(["-x", reader.language] if reader.language != "c" else [])]
        found, rejected = probes.evaluate_constants(reader.header, cflags, names)
    values, folder = {c.name: c for c in found}, pathlib.Path(reader.header).parent
    for c in ours:
        if c.name in rejected:
            yield c, "unchecked", {"why": rejected[c.name] if cpp else f"C: {rejected[c.name]}"}
        elif c.name in values and c.value is None:
            yield c, "unchecked", {"why": "the value in Blood is not a literal of its type"}
        elif c.name in values:
            theirs_is, file = values[c.name], theirs[c.name].location.file.name
            if same_value(c, theirs_is):
                yield c, "correct", {}
                continue
            differ = f"Blood has {c.value!r}, C has {shown(theirs_is)}"
            # In a namespace of C++ it may be another constant than the one that Blood means.
            inside = cpp and exprs[c.name].count("::") > 1
            # A name such as `BUFSIZ` may come from any header that this one includes, and a macro `MAX` in a source
            # file is its own business. An enumerator of that file is not: a shim declares them for its callers.
            near = file == reader.header or folder.name != "include" and pathlib.Path(file).parent == folder
            enumerator = theirs[c.name].kind == K.ENUM_CONSTANT_DECL and file == reader.header
            shared = enumerator or pathlib.Path(reader.header).suffix.lower() not in SOURCES
            sure = near and not inside and shared
            if sure and not close(c, theirs_is):
                yield c, "incorrect", {"differences": [differ]}
            else:
                where = f"{exprs[c.name][2:]} in {file}" if inside else f"in {file}"
                other = "almost the same" if close(c, theirs_is) else f"{where}: it may be another constant"
                yield c, "unchecked", {"why": f"{differ}, {other}"}


def shown(c) -> str:
    if c.kind in ("f32", "f64"):
        return repr(number(c))
    return repr(c.value.decode(errors="replace")) if c.kind == "string" else str(c.value)


def blood_files(paths: list[str]) -> list[str]:
    """A folder stands for every Blood file in it but the hidden ones, which Blood does not read either."""
    found = {}
    for path in map(pathlib.Path, paths):
        inside = [path]
        if path.is_dir():
            visible = (p for p in path.rglob("*.blood") if not re.search(r"/\.", f"/{p.relative_to(path)}"))
            inside = sorted(p for p in visible if p.is_file())
        if not inside:
            raise Failure("no Blood files in the folder", "pass a folder that has .blood files", [str(path)])
        for p in inside:
            found.setdefault(p.resolve(), str(p))
    return list(found.values())


def check(header: str, files: list[str], include, define, before, pairs: list[str], std: str | None = None) -> dict:
    texts, files = [], blood_files(files)
    for name in files:
        try:
            texts.append(pathlib.Path(name).read_bytes().decode())
        except OSError as e:
            raise Failure("bindings not found", "pass the path of an existing Blood file", [str(e)]) from e
        except UnicodeDecodeError as e:
            raise Failure("bindings are not UTF-8", "save the Blood file as UTF-8", [f"{name}: {e}"]) from e
    invalid = [p for p in pairs if not re.fullmatch(r"[\w.]+=((struct|union|enum) )?\w+", p)]
    if invalid:
        raise Failure("invalid --struct", "pass --struct BloodStruct=CStruct", invalid)
    chosen: dict[str, str] = {}
    duplicates: list[str] = []
    for p in pairs:
        blood_name, c_name = p.split("=", 1)
        if blood_name in chosen and blood_name not in duplicates:
            duplicates.append(blood_name)
        chosen[blood_name] = c_name
    if duplicates:
        raise Failure("duplicate --struct", "pair each Blood type with one C type", duplicates)
    try:
        functions, structs, enums = source.read(texts)
        ours = source.constants(texts)
    except source.Unreadable as e:
        raise Failure(
            "could not read the Blood file", "check it with `blood check`", [f"{files[e.at[0]]}:{e.at[1]}: {e}"]
        ) from e
    reader = Standard(std, header, [], include, define, before)
    checker = Checker(reader, structs, chosen, [t for x in texts for t in source.Tokens(x).items], enums=enums)
    report = {"ok": True, "correct": [], "incorrect": [], "unchecked": []}

    def place(at: tuple) -> dict:
        return {"file": files[at[0]], "line": at[1]}

    # `fn name() -> CFn<...>` with the symbol of a `@c_fn` gives C one of our own functions.
    defined = set(re.findall(r'\0@(?:c_fn|export)\0\(\0r?"(\w+)"', checker.tokens))
    for f in functions:  # first, everything that each Blood struct stands for, so that order does not matter
        checker.function(f)
    checker.compared.clear()  # they were compared before all uses were known
    for f in functions:
        getter = f.by_attribute and not f.params and f.result and "CFn" in text(f.result)
        if getter and f.symbol in defined and f.symbol not in checker.functions:
            continue
        wrong, unknown = checker.function(f)
        kind, more = "correct", stated(checker.notes)
        if wrong:
            kind, more = "incorrect", {"differences": wrong}
        elif unknown:
            kind, more = "unchecked", {"why": "; ".join(unknown)}
        report[kind].append({"function": f.name, "symbol": f.symbol, **place(f.at), **more})
    holders: dict[str, set] = {}
    for s in structs.values():
        for _, t in s.fields:
            while t.name == "[]":
                t = t.args[0]
            holders.setdefault(t.name, set()).add(s.name)
    results = {}
    for s in structs.values():
        if s.name not in chosen:
            if s.repr == "transparent" or address(s) or checker.placeholder(s.name):
                continue  # `Address` is checked where it is used
            if s.name in checker.ours and not checker.candidates(s.name)[0]:
                continue
            if not s.repr and s.name not in checker.uses:
                continue  # an ordinary Blood struct
        results[s.name] = checker.struct(s)

    def covered(name: str, seen: tuple = ()) -> bool:
        """Every struct that holds it was compared, directly or as part of its own holders."""

        def compared(h: str) -> bool:
            kind = results.get(h, ("",))[0]
            return kind == "correct" or (kind == "unchecked" and h not in seen and covered(h, (*seen, name)))

        held = holders.get(name, set())
        return bool(held) and all(map(compared, held))

    for name, (kind, entry) in results.items():
        if kind != "unchecked" or name in checker.uses or name in chosen or not covered(name):
            report[kind].append(
                {"struct": name, **place(structs[name].at), **entry}
            )  # else: compared as part of the structs that hold it
    for name, e in enums.items():
        if name in checker.chosen_enums:
            kind, entry = checker.enum(e)
            report[kind].append({"enum": name, **place(e.at), **entry})
    for c, kind, more in constants(reader, ours):
        report[kind].append({"constant": c.name, **place(c.at), **more})
    if not any(report[k] for k in ("correct", "incorrect", "unchecked")):
        raise Failure(
            "nothing to check", "pass files with an `extern service`, a @repr(C) struct or a constant of C", files
        )
    report["ok"] = not report["incorrect"]
    return report
