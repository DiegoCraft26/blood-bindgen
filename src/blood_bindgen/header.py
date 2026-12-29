"""Read a C header with libclang into the model."""

import contextlib
import fnmatch
import os
import re
import subprocess
from collections import Counter
from ctypes import c_char_p
from dataclasses import replace
from itertools import count

from clang import cindex
from clang.cindex import CursorKind as K
from clang.cindex import TypeKind as T

from . import comments, layout, names, pointers, probes, target, wrap
from .comments import kind
from .ctype import (
    ARRAY_TYPES,
    CHARS,
    FIXED,
    FUNCTION_TYPES,
    INTS,
    NAMED,
    VA_LIST_STRUCTS,
    Skip,
    c_convention,
    const_target,
    fixed,
    innermost,
    is_va_list,
    read_only,
)
from .model import (
    Address,
    Array,
    Callback,
    Constant,
    CString,
    Failure,
    First,
    Function,
    Library,
    Param,
    Pointer,
    Record,
    Scalar,
    Struct,
    Void,
    has_storage,
)

# A header may hold bytes that are not UTF-8, in a comment or a string, and reading such a token would raise.
cindex.c_interop_string.value = property(
    lambda s: None if (v := c_char_p.value.__get__(s)) is None else v.decode(errors="replace")
)
# libclang knows types that its Python bindings do not, such as _Float16 (32), __bf16 (39) and what an Objective-C `id`
# points to (161): reading one would raise.
for number in (*range(32, 40), *range(161, 164)):
    with contextlib.suppress(ValueError):  # the bindings have it
        T(number)


def body(macro) -> list[str]:
    """The tokens after the name. libclang leaves a line continuation on the token that follows it."""
    return [t.spelling.replace("\\\n", "").strip() for t in macro.get_tokens()][1:]


def balanced(name: str, definitions: dict, known: dict) -> bool:
    """Whether every bracket in the expansion of a macro is closed. `known` caches what each macro leaves open."""
    stack = [name]  # not recursion: a header may define thousands of macros, each from the one before
    while stack:
        current = stack[-1]
        macro = definitions.get(current)
        function_like = macro and cindex.conf.lib.clang_Cursor_isMacroFunctionLike(macro)
        tokens = [] if not macro or function_like else body(macro)
        if current not in known:
            known[current] = ""  # a macro does not expand inside itself
            stack += [t for t in tokens if t in definitions and t not in known]
            continue
        stack.pop()
        left, before = "".join(t if t in tuple("()[]{}") else known.get(t, "") for t in tokens), None
        while left != before:
            left, before = re.sub(r"\(\)|\[\]|\{\}", "", left), left
        known[current] = left
    return not known[name]


# Files that `check` reads as another language than C, for their `extern "C"` functions.
LANGUAGES = {x: "c++" for x in (".C", ".c++", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx")}
LANGUAGES |= {".mm": "objective-c++", ".m": "objective-c"}

# What `--variadic` takes, as (Param.how, type). C promotes the narrower types, so no function gets one there.
VARIADIC = {k: ("value", Scalar(k, int(k[1:]) // 8)) for k in ("i32", "u32", "i64", "u64", "f64")}
VARIADIC |= {"str": ("nullable", CString()), "ptr": ("nullable", Pointer(False, Void()))}


def shapes(variadic: list[str]) -> dict[str, list[tuple]]:
    """{function: the types after `...` of each call} from `FUNCTION=TYPE,TYPE`."""
    found: dict[str, list[tuple]] = {}
    for x in dict.fromkeys(variadic):
        name, _, types = x.partition("=")
        shape = tuple(types.split(","))
        if not name or not all(t in VARIADIC for t in shape):
            raise Failure("invalid --variadic", f"write FUNCTION=TYPE,TYPE with {', '.join(VARIADIC)}", [x])
        found.setdefault(name, []).append(shape)
    return found


class Reader:
    def __init__(
        self,
        header: str,
        allow: list[str],
        include: list[str],
        define: list[str],
        before: list[str],
        package: str | None = None,
        pointers: list[str] = (),
        arrays: list[str] = (),
        variadic: list[str] = (),
        exclude: list[str] = (),
    ):
        if not os.path.isfile(header):
            raise Failure(
                "header not found", "pass the path of an existing C header, such as /usr/include/zlib.h", [header]
            )
        # Absolute, because the C probes are compiled from other folders.
        self.header = os.path.abspath(header)
        # Both go inside `#include "..."`, where a quote would end the name and include another file.
        if bad := [p for p in (self.header, *before) if re.search(r'["\r\n]', p)]:
            raise Failure("unusable header path", "rename it: no quotes or line breaks", [repr(p) for p in bad])
        self.allow = allow
        self.used: set[str] = set()  # the patterns of `allow` that match something
        self.exclude = exclude
        self.excluded_used: set[str] = set()  # the patterns of `exclude` that match something
        self.package = package  # set by --wrap
        # `function.parameter` globs, from --pointer and --array.
        self.overrides = [(x, how) for how, globs in (("array", arrays), ("pointer", pointers)) for x in globs]
        self.shapes = shapes(variadic)
        self.matched: set[str] = set()
        self.written: set[str] = set()  # USRs of structs that some function can write to
        self.cflags = [f"-I{os.path.abspath(p)}" for p in include] + [f"-D{d}" for d in define]
        for h in before:
            self.cflags += ["-include", h]
        self.lib = Library()
        suffix = os.path.splitext(self.header)[1]
        self.language = LANGUAGES.get(suffix) or LANGUAGES.get(suffix.lower(), "c")  # `.C` is C++, and `.c` is C
        self.tu = self.parse()
        self.top = list(self.global_scope(self.tu.cursor))
        self.typedefs: dict[str, str] = {}  # struct USR -> typedef name
        self.aliased: dict[str, str] = {}  # typedef name of a struct -> its USR
        self.lent: set[str] = set()  # USRs of structs that C hands out by pointer
        self.symbols: dict[str, str] = {}  # function -> linker symbol, which a redeclaration may change
        self.anonymous: dict[int, str] = {}  # hash of a record without a name -> the name given to it
        self.fields: dict[int, tuple] = {}  # hash of a C field -> the doc key of where it ended up
        self.taken: set[str] = set()  # names that C declares, which a given name must avoid
        self.linked: set[str] = set()  # names and symbols of every function and variable
        self.named: dict[tuple, str] = {}  # (is a typedef, C name) of a record -> its name in Blood
        self.records: dict[str, str] = {}  # record USR -> the same, for its comments
        self.aliases: set[str] = set()  # every typedef name
        self.scan()

    def parse(self, intrinsics: tuple = ("-D__IMMINTRIN_H", "-D__ARM_NEON_H")):
        try:
            resources = subprocess.run(
                ["clang", "-print-resource-dir"], capture_output=True, text=True, check=True, timeout=probes.TIMEOUT
            ).stdout.strip()
            flags = target.libclang_args()
        except (OSError, subprocess.CalledProcessError) as e:
            raise Failure(
                "clang is not available",
                "install clang and put it on PATH; on macOS, run xcode-select --install",
                [str(e)],
            ) from e
        # Included, not parsed as the main file: `#pragma once` and __INCLUDE_LEVEL__ guards need that.
        main = "blood_bindgen_main"
        tu = cindex.Index.create().parse(
            main,
            unsaved_files=[(main, f'#include "{self.header}"\n')],
            # The pip libclang may be older than clang and fail on its intrinsics, which few headers need.
            args=[
                "-x",
                self.language,
                "-ferror-limit=0",
                # Ignore warnings even when a pragma in the header makes them errors. The diagnostics
                # that are errors in their own right, such as -Wimplicit-function-declaration and
                # -Wint-conversion, are still reported, so no list of flags to keep has to be maintained.
                "-w",
                *flags,
                *intrinsics,
                "-isystem",
                resources + "/include",
                *self.cflags,
            ],
            options=cindex.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD,
        )
        errors = [d for d in tu.diagnostics if d.severity >= 3]
        if "++" in self.language:  # an older libclang may not read the bodies of a newer standard library
            system = cindex.conf.lib.clang_Location_isInSystemHeader
            errors = [d for d in errors if d.severity > 3 or not system(d.location)]
        if not intrinsics:  # what an older libclang cannot read there does not matter, unless the header needs it
            errors = [d for d in errors if d.severity > 3 or not str(d.location.file).startswith(resources)]
        elif errors:
            try:
                return self.parse(())
            except Failure:
                pass  # the errors without them are easier to read
        bad = [str(d) for d in errors]
        if bad:
            text = "\n".join(bad)
            if re.search(r"type name '(namespace|class|template|using)'|error: '\w+' file not found", text):
                fix = "this is a C++ header: pass a C one, or to `check`, a .cpp file that includes it"
            elif "file not found" in text:
                fix = "pass the missing folders with -I, or --pkg-config NAME if pkg-config knows the library"
            elif "unknown type name" in text:
                fix = "include the header that declares the type first, for example --include stdio.h"
            elif "included directly" in text:
                fix = "bind a header that only has the #include that the message names, with --allow 'prefix*'"
            else:
                fix = "if the header is right, define the macros that it expects with -D"
            raise Failure(
                "clang could not parse the header", fix, [d.replace(main, "after the header") for d in bad[:5]]
            )
        return tu

    def allowed(self, c) -> bool:
        """Without --allow: only what the header itself declares, not what it includes."""
        if self.exclude:
            excluded = [p for p in self.exclude if fnmatch.fnmatchcase(c.spelling, p)]
            if excluded:
                self.excluded_used.update(excluded)
                return False
        if self.allow:
            found = [p for p in self.allow if fnmatch.fnmatchcase(c.spelling, p)]
            self.used.update(found)
            return bool(found)
        return c.location.file is not None and c.location.file.name == self.header

    def declared(self, cursor):
        """Every global name, including the tags and constants declared inside records."""
        for c in cursor.get_children():
            yield c.spelling
            if kind(c) in (K.STRUCT_DECL, K.UNION_DECL, K.ENUM_DECL):
                yield from self.declared(c)

    def global_scope(self, cursor):
        """What a C header declares at the top, and in C++ also what is in a namespace or `extern "C"`."""
        for c in cursor.get_children():
            if "++" not in self.language:
                yield c
            elif kind(c) in (K.LINKAGE_SPEC, K.UNEXPOSED_DECL, K.NAMESPACE):
                yield from self.global_scope(c)
            elif kind(c) and (c.kind != K.FUNCTION_DECL or target.symbol(c.mangled_name) == c.spelling):
                yield c  # any other function has a mangled name, which Blood does not write

    def scan(self):
        self.taken.update(self.declared(self.tu.cursor))
        heads = Counter()  # struct USR -> how many structs start with it
        for c in self.top:
            if c.kind in (K.FUNCTION_DECL, K.VAR_DECL):
                self.linked.update((c.spelling, target.symbol(c.mangled_name) or c.spelling))
            elif c.kind == K.MACRO_DEFINITION:
                self.lib.macros.add(c.spelling)
            if c.kind == K.TYPEDEF_DECL:
                self.aliases.add(c.spelling)
                t = c.underlying_typedef_type.get_canonical()
                if t.kind == T.RECORD and not t.is_const_qualified():
                    self.aliased[c.spelling] = usr = t.get_declaration().get_usr()
                    self.typedefs.setdefault(usr, c.spelling)
            elif c.kind == K.STRUCT_DECL and c.is_definition() and (first := next(iter(c.type.get_fields()), None)):
                t = first.type.get_canonical()
                if t.kind == T.RECORD:
                    heads[t.get_declaration().get_usr()] += 1
            elif c.kind == K.FUNCTION_DECL:
                allowed = self.allowed(c)
                if allowed:
                    self.symbols[c.spelling] = target.symbol(c.mangled_name)
                args = [a.type.get_canonical() for a in c.get_arguments()]
                for t in (a.type for a in c.get_arguments()):
                    k = t.get_canonical()
                    with contextlib.suppress(ValueError):  # a type that this libclang does not know: `_Float16`
                        if k.kind in (T.POINTER, *ARRAY_TYPES) and not read_only(t):
                            p = k.element_type if k.kind in ARRAY_TYPES else k.get_pointee()
                            self.written.add(p.get_declaration().get_usr())
                # `S *new()` or `int open(S **out)`: S belongs to C, so a copy of it must never go back.
                pointers.lend(self.lent, [c.result_type.get_canonical(), *(t.get_pointee() for t in args)], c, allowed)
            elif c.kind == K.VAR_DECL and self.package and self.allowed(c):
                t = c.type.get_canonical()
                while t.kind == T.POINTER or t.kind in ARRAY_TYPES:
                    pointers.lend(self.lent, [t], c, True)
                    t = (t.get_pointee() if t.kind == T.POINTER else t.element_type).get_canonical()
        # A base type, like `spa_pod`: a copy would lose the rest of the longer struct.
        self.lent.update(usr for usr, n in heads.items() if n > 2)

    # Types

    def scalar(self, t) -> Scalar | None:
        while t.kind in (T.ELABORATED, T.TYPEDEF):
            d = t.get_declaration()
            if d.kind != K.TYPEDEF_DECL:
                break
            kinds = ("u64", "ulong") if d.spelling == "size_t" else ("i64", "long")
            if d.spelling in NAMED and INTS.get(t.get_canonical().kind) in kinds:  # a header may declare its own
                return Scalar(NAMED[d.spelling], 8)
            t = d.underlying_typedef_type
        c = t.get_canonical()
        if c.kind == T.ENUM:
            kind = INTS.get(c.get_declaration().enum_type.get_canonical().kind)
            return fixed(Scalar(kind, c.get_size())) if kind else None
        return Scalar(INTS[c.kind], c.get_size()) if c.kind in INTS else None

    def record(self, t, path: tuple[str, str] | None = None, made: list[str] | None = None) -> str:
        """Name of a struct or union; `path` (parent, field) names one without a name, and `made` collects those."""
        d = t.get_canonical().get_declaration()
        if d.spelling in VA_LIST_STRUCTS:
            raise Skip("va_list")
        lib = self.lib
        typedef = self.typedefs.get(d.get_usr())
        name = c_name = typedef or d.spelling
        anonymous = not re.fullmatch(r"\w+", name, re.ASCII)  # or a name that Blood cannot write
        if anonymous:
            if d.hash in self.anonymous:  # not the USR: two unions in the same struct may share it
                return self.anonymous[d.hash]
            if not path:
                raise Skip("anonymous struct")
            name = "_".join(path)
            name = self.type_name(name, name in self.taken)
        else:
            # Not by USR: a `struct S` first seen in a prototype has its own, and is bound as one type.
            if (key := (bool(typedef), name)) not in self.named:
                # `struct Foo` yields to a `typedef struct Bar Foo`, which C code writes without `struct`.
                usr = d.get_usr()
                self.named[key] = self.type_name(name, not typedef and self.aliased.get(name, usr) != usr)
            name = self.records[d.get_usr()] = self.named[key]
            if name in lib.structs or name in lib.opaque:
                return name
        full = d.get_definition()
        if full is None:
            lib.opaque[name] = True
            return name
        union, inner = full.kind == K.UNION_DECL, []
        if anonymous:  # before its fields, which may want the same name
            self.anonymous[d.hash] = name
        try:
            if full.type.get_size() > 1 << 18:  # verify overflows the stack of Blood
                raise Skip("over 256 KiB")
            fields, members, unnamed = self.layout(full.type, name, union, inner)
            if not typedef:
                c_name = f"{'union' if union else 'struct'} {c_name}"
            lib.structs[name] = Struct(
                name,
                None if anonymous else c_name,
                full.type.get_size(),
                full.type.get_align(),
                fields,
                members,
                union,
                unnamed,
            )
        except Skip as e:
            # Nothing would check the types named inside a record that is left out.
            for child in inner:
                del lib.structs[child]
            self.anonymous = {k: v for k, v in self.anonymous.items() if v not in inner}
            if anonymous:  # the record that holds it reports why
                del self.anonymous[d.hash]
                raise
            lib.opaque[name] = True
            kind = "union" if union else "struct"
            lib.skipped.append(
                {"name": c_name or name, "kind": kind, "why": str(e), "effect": "opaque, usable only behind a pointer"}
            )
            return name
        if anonymous:
            made += [*inner, name]  # `made` exists, because a name needs a path
        return name

    def type_name(self, wanted: str, yields: bool) -> str:
        # `wanted` may be in no declaration that was seen: a tag of a parameter list, or `outer_field`.
        used = names.reserved([wanted]) | {"Self", *self.named.values(), *self.anonymous.values()}
        if yields:
            used.add(wanted)
        return names.unique([wanted], used, self.taken)[0]

    def layout(self, t, name: str, union: bool, made: list[str]):
        """The fields of the Blood struct, the C members that need accessors, and which fields have no name in C."""
        named, unnamed = [], set()
        members = layout.members(t, union)
        used = {f.spelling for f, _, anonymous in members if not anonymous}
        for f, offset, anonymous in members:
            field = f.spelling
            if anonymous:
                field = next(x for n in count() if (x := f"anon{n}") not in used)
                used.add(field)
                unnamed.add(field)
            if not re.fullmatch(r"\w*", field, re.ASCII):
                raise Skip("name that is not ASCII")
            if f.is_bitfield():  # one without a name is only padding
                value = fixed(self.scalar(f.type)) if field else None
            else:
                value = self.value(f.type, True, (name, field), made)
            named.append((f, field, offset, value))
            self.fields[f.hash] = ("field", name, field)
        if union:
            return layout.union_fields(self.lib.structs, t, named), [], frozenset(unnamed)
        fields, accessors = layout.struct_fields(self.lib.structs, t, named)
        return fields, accessors, frozenset(unnamed)

    def pointee(self, p):
        c = p.get_canonical()
        if c.kind == T.VOID or c.kind in FUNCTION_TYPES:
            return Void()
        if c.kind == T.RECORD:
            try:
                name = self.record(p)
            except Skip as e:
                if str(e) == "va_list":
                    raise
                return Void()
            return Record(name)
        if c.kind == T.POINTER:
            return self.pointer(c)
        if c.kind == T.CONSTANTARRAY and c.element_count:
            element = self.pointee(c.element_type)
            # Blood must know the size of an element, and a pointer in memory may be NULL.
            sized = isinstance(element, (Scalar, Array)) or getattr(element, "name", None) in self.lib.structs
            if not sized:
                raise Skip(f"type {p.spelling}")
            return Array(element, c.element_count)
        scalar = self.scalar(p)
        if not scalar:
            raise Skip(f"type {p.spelling}")
        return scalar

    def pointer(self, t) -> Pointer:
        p = t.get_canonical().get_pointee()
        const = const_target(p)
        return Pointer(const, fixed(self.pointee(t.get_pointee() if t.kind == T.POINTER else p)))

    def value(self, t, in_struct: bool = False, path=None, made=None):
        c = t.get_canonical()
        if c.kind == T.CONSTANTARRAY:
            if not c.element_count:
                raise Skip("zero-length array")
            return Array(self.value(c.element_type, in_struct, path, made), c.element_count)
        if c.kind == T.POINTER:
            return Address() if in_struct else self.pointer(t)
        if c.kind == T.RECORD:
            name = self.record(t, path, made)
            if name not in self.lib.structs:
                raise Skip(f"by-value field of unsupported type {t.spelling}")
            if not in_struct and has_storage(self.lib.structs, Record(name)):
                raise Skip("by-value struct with bit-fields or packed members")
            return Record(name)
        scalar = self.scalar(t)
        if not scalar:
            raise Skip(f"type {t.spelling}")
        return fixed(scalar) if in_struct else scalar

    def callback(self, p) -> Callback:
        f = p.get_canonical()
        if f.kind != T.FUNCTIONPROTO or f.is_function_variadic():
            raise Skip("callback without a fixed prototype")
        if not c_convention(f):
            raise Skip("calling convention")
        args = tuple(self.argument(x) for x in f.argument_types())
        r = f.get_result()
        return Callback(args, None if r.get_canonical().kind == T.VOID else self.nested(r))

    def argument(self, t):
        """What a callback gets may stay an untyped pointer: a variadic callback, say."""
        if is_va_list(t):
            raise Skip("va_list")
        try:
            return self.nested(t)
        except Skip:
            return self.value(t)

    def nested(self, t):
        """A parameter or result of a callback, which may be a callback too."""
        p = t.get_canonical().get_pointee()
        return self.callback(p) if p.kind in FUNCTION_TYPES else self.value(t)

    def result(self, t):
        c = t.get_canonical()
        if c.kind == T.VOID:
            return None
        if c.kind != T.POINTER:
            return self.value(t)
        p = c.get_pointee()
        if p.kind in FUNCTION_TYPES:
            if not self.package:
                raise Skip("returns a function pointer")
            return self.callback(p)
        return CString() if p.is_const_qualified() and p.kind in CHARS else self.pointer(c)

    # Walk

    def enums(self, cursor):
        """Also the enums declared inside structs, which are global in C."""
        for c in cursor.get_children():
            if kind(c) == K.ENUM_DECL and c.is_definition():
                yield c
            elif kind(c) in (K.STRUCT_DECL, K.UNION_DECL):
                yield from self.enums(c)

    def constants(self, macros: dict, seen: set):
        """Enum constants, and the object-like macros that are still defined after the header."""
        definitions = {c.spelling: c for c in self.top if c.kind == K.MACRO_DEFINITION}
        enumerators = [
            (e, c.enum_type)
            for c in self.enums(self.tu.cursor)
            for e in c.get_children()
            if kind(e) == K.ENUM_CONSTANT_DECL and self.allowed(e)
        ]
        names = [*macros, *(e.spelling for e, _ in enumerators)]
        defined = probes.defined(self.header, self.cflags, list(dict.fromkeys(names)))
        function_like = cindex.conf.lib.clang_Cursor_isMacroFunctionLike
        for e, t in enumerators:
            name, macro = e.spelling, definitions.get(e.spelling)
            itself = ([name], ["(", name, ")"])
            if name in defined and macro and not function_like(macro) and body(macro) not in itself:
                macros[name] = macro  # C code gets the macro, not the enum constant
                continue
            width = INTS.get(t.get_canonical().kind)
            if not width:
                self.skip(name, "enum", Skip(f"type {t.spelling}"))
                continue
            # libclang reads the sign from the type as written, which a typedef hides.
            bits = 1 if width == "bool" else 8 * t.get_canonical().get_size()
            value = e.enum_value % (1 << bits)
            if width.startswith(("i", "long")) and value >> (bits - 1):
                value -= 1 << bits
            self.lib.constants.append(Constant(name, FIXED.get(width, width), value))
        known = {c.name for c in self.lib.constants}
        values, brackets = [], {}
        for name, macro in macros.items():
            if name not in defined or name in known or name in seen:  # a macro may shadow a real function
                continue
            if function_like(macro):
                self.skip(name, "macro", Skip("function-like macro"))
            elif len(list(macro.get_tokens())) == 1:
                continue
            elif not balanced(name, definitions, brackets):
                self.skip(name, "macro", Skip("not a value"))  # it would break the lines after it in C
            else:
                values.append(name)
        constants, rejected = probes.evaluate_constants(self.header, self.cflags, values)
        calls = {n for n, m in definitions.items() if function_like(m)}
        for name in self.function_aliases([n for n, why in rejected.items() if why == "function alias"], calls):
            del rejected[name]
        for name, why in rejected.items():
            self.skip(name, "macro", Skip(why))
        self.lib.constants += constants

    def function_aliases(self, macros: list[str], calls: set[str]) -> list[str]:
        """Bind the macros that only rename a function, as `#define EVP_MD_size EVP_MD_get_size` does."""
        # Not the wrapped ones: their symbol is not the one of the function that the macro names.
        # Nor one that a function-like macro covers: in C, a call of the alias would run the macro.
        bound = {f.name: f for f in self.lib.functions if not f.body and f.name not in calls}
        if not macros:
            return []
        source = f'#include "{self.header}"\n' + "".join(f'"{n}" {n}\n' for n in macros)
        lines = re.findall(r'^"(\w+)" (\w+)$', probes.preprocess(source, self.cflags), re.M | re.ASCII)
        found = [(name, bound[target]) for name, target in lines if target in bound]
        # `variadic` is the C name that `verify` asks clang for: it #undefs every macro first.
        self.lib.functions += [replace(f, name=name, variadic=f.name) for name, f in found]
        return [name for name, _ in found]

    def variable(self, c):
        """A function that reads a global variable, and one that writes it unless it is const."""
        t = c.type.get_canonical()
        try:
            element, sizes = t.element_type if t.kind in ARRAY_TYPES else None, ""
            if element and element.get_canonical().kind in ARRAY_TYPES:
                element, sizes = innermost(t)
            if not re.fullmatch(r"\w+", c.spelling, re.ASCII):
                raise Skip("symbol that Blood cannot write")
            if t.kind == T.VOID:  # `extern void _end;` only has an address
                raise Skip(f"type {t.spelling}")
            if c.storage_class == cindex.StorageClass.REGISTER:  # a setter would write the register itself
                raise Skip("register variable")
            const = read_only(c.type) if element else t.is_const_qualified()
            value = First(const, fixed(self.pointee(element))) if element else self.result(c.type)
            # Every C file has its own copy of a static one, and an address in it may be of that copy.
            fixed_value = const and (isinstance(value, CString) or not pointers.holds_pointer(t))
            if c.storage_class == cindex.StorageClass.STATIC and not fixed_value:
                raise Skip("static variable")
            # The library does not export a hidden one.
            if c.storage_class != cindex.StorageClass.STATIC and cindex.conf.lib.clang_getCursorVisibility(c) == 1:
                raise Skip("hidden symbol")
            self.lib.functions.append(wrap.getter(self.package, c, value, sizes))
        except Skip as e:
            self.skip(c.spelling, "variable", e)
            return
        if const or element:
            return
        name = f"set_{c.spelling}"
        try:
            # Any function or variable of C, so that `set_x` never means something else than in C.
            if name in self.linked or name in self.lib.macros or any(x.name == name for x in self.lib.functions):
                raise ValueError("the name is taken")
            self.lib.functions.append(wrap.setter(self.package, c, value, self.taken))
        except ValueError as e:
            self.skip(name, "variable", e)

    def compile_wrappers(self):
        """Leave out the wrappers that would not mean what the header says."""
        wrapped = [f for f in self.lib.functions if f.body]
        if not wrapped:
            return
        if defined := wrap.defined(self.header, self.cflags):
            self.drop(wrapped, f"the header defines {defined[0]}, which wrappers.c would define again")
            return
        taken = self.taken | self.linked
        self.drop([f for f in wrapped if f.symbol in taken], "the wrapper symbol is taken")
        names = {f.symbol: f.variable or f.name for f in self.lib.functions if f.body}
        types = {f.symbol: self.aliases & set(re.findall(r"\w+", f.prototype)) for f in self.lib.functions if f.body}
        replaced = wrap.replaced(self.header, self.cflags, sorted({*names.values(), *set().union(*types.values())}))
        gone = [f for f in self.lib.functions if f.body and ({names[f.symbol]} | types[f.symbol]) & replaced]
        self.drop(gone, "a macro replaces the name")
        self.drop(wrap.rejected(self.header, self.cflags, self.lib.functions), "C cannot compile the wrapper")

    def variants(self, f: Function) -> list[Function]:
        """One function for each shape of the call that the user wants: Blood declares the arguments after `...`."""
        found = []
        for shape in self.shapes[f.name]:
            name = "_".join([f.name, *shape])
            if name in self.taken or any(x.name == name for x in self.lib.functions):
                self.skip(name, "function", Skip("the name is taken"))
                continue
            used = {p.name for p in f.params}
            more = names.unique([f"arg{i}" for i in range(len(shape))], used)
            extra = [Param(n, *VARIADIC[t]) for n, t in zip(more, shape, strict=True)]
            found.append(Function(name, f.symbol, [*f.params, *extra], f.result, variadic=f.name, fixed=len(f.params)))
        return found

    def drop(self, functions: list[Function], why: str):
        for f in functions:
            self.lib.functions.remove(f)
            self.skip(f.name, "variable" if f.variable else "function", Skip(why))

    def skip(self, name: str, kind: str, why: Exception):
        self.lib.skipped.append({"name": name, "kind": kind, "why": str(why)})

    def read(self, docs: bool = True) -> Library:
        if self.language != "c":
            raise Failure("not a C header", "only `check` reads C++ and Objective-C", [self.header])
        seen, macros, variables = set(), {}, []
        for c in self.top:
            name = c.spelling
            tag = c.kind in (K.STRUCT_DECL, K.UNION_DECL)  # tags are a namespace of their own in C
            if not name or "(" in name or not self.allowed(c) or (name in seen and not tag):
                continue
            if c.kind == K.FUNCTION_DECL:
                seen.add(name)
                try:
                    static = c.storage_class == cindex.StorageClass.STATIC
                    if static and not (self.package and c.get_definition()):
                        raise Skip("static inline")
                    if c.type.kind != T.FUNCTIONPROTO:
                        raise Skip("no prototype")
                    if c.type.is_function_variadic():
                        self.matched.add(name)
                        if name not in self.shapes:
                            raise Skip("variadic")
                    elif name in self.shapes:
                        raise Failure("--variadic cannot apply here", "the function has no `...`", [name])
                    if c.get_definition() and not static:
                        raise Skip("inline")
                    # The library does not export a hidden one.
                    if not static and cindex.conf.lib.clang_getCursorVisibility(c) == 1:
                        raise Skip("hidden symbol")
                    if c.availability == cindex.AvailabilityKind.NOT_AVAILABLE:
                        raise Skip("unavailable")
                    if not static and self.symbols[name] in names.RUNTIME:
                        raise Skip("Blood has its own function with this symbol")
                    if not static and not c_convention(c.type.get_canonical()):
                        raise Skip("calling convention")
                    d = c.get_definition() if static else c  # a prototype may leave the parameters unnamed
                    if self.symbols[name] is None:
                        raise Skip("symbol without the _ prefix")
                    f = Function(name, self.symbols[name], pointers.params(self, d), self.result(c.result_type))
                    if static or isinstance(f.result, Callback) or any(p.how == "out_callback" for p in f.params):
                        if name in self.shapes:  # a wrapper cannot pass on `...`
                            raise Skip("variadic function that needs a wrapper")
                        wrap.function(self.package, d, f, self.taken)
                    # `__asm__` can give any string; Blood takes less, and a quote would end the literal.
                    if not re.fullmatch(r"\w+ [A-Za-z_][\w.]*", f"{name} {f.symbol}", re.ASCII):
                        raise Skip("symbol that Blood cannot write")
                    self.lib.functions += self.variants(f) if name in self.shapes else [f]
                except Skip as e:
                    self.skip(name, "function", e)
            elif (c.kind in (K.STRUCT_DECL, K.UNION_DECL) and c.is_definition()) or (
                c.kind == K.TYPEDEF_DECL
                and c.underlying_typedef_type.get_canonical().kind == T.RECORD
                and not is_va_list(c.underlying_typedef_type)  # a struct on arm64 Linux, an array on x86-64
            ):
                try:
                    self.record(c.type)
                except Skip as e:
                    what = {K.STRUCT_DECL: "struct", K.UNION_DECL: "union"}.get(c.kind, "typedef")
                    self.skip(name, what, e)
            elif c.kind == K.VAR_DECL:
                seen.add(name)
                if self.package:
                    variables.append(c)
                else:
                    self.skip(name, "variable", Skip("global variable"))
            elif c.kind == K.MACRO_DEFINITION:
                macros[name] = c  # the last definition counts
        for c in variables:
            self.variable(c)
        if unused := [x for x in self.shapes if x not in self.matched]:
            raise Failure("no variadic function for --variadic", "write its name as in the header", unused)
        if unused := [x for x, _ in self.overrides if x not in self.matched]:
            fix = "write function.parameter as in bindings.blood, without r#; * matches any text"
            raise Failure("no parameter matches --pointer or --array", fix, unused)
        self.compile_wrappers()
        self.constants(macros, seen)
        lib = self.lib
        used = names.reserved(self.taken) | {*lib.structs, *lib.opaque}  # types come first
        for c, blood in zip(lib.constants, names.unique([c.name for c in lib.constants], used), strict=True):
            c.blood = blood
        lib.probe = names.probe_prefix(self.taken | self.linked)
        if docs:
            bound = {x.name for x in (*lib.functions, *lib.constants)} | lib.structs.keys() | lib.opaque.keys()
            lib.docs = comments.collect(self.tu, self.typedefs, self.fields, bound | self.shapes.keys(), self.records)
            for f in lib.functions:
                if f.sizes:  # the type only says what the first element is
                    doc = lib.docs.get(("function", f.name))
                    size = f"The first element of `{f.name}{f.sizes}`."
                    lib.docs["function", f.name] = f"{doc}\n{size}" if doc else size
                if f.variadic and (doc := lib.docs.get(("function", f.variadic))):
                    lib.docs["function", f.name] = doc
        return self.lib
