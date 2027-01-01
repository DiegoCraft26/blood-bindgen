"""Read a C header with libclang into the model."""

import contextlib
import fnmatch
import glob
import itertools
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
from .blood import omission
from .comments import RECORDS, SCOPES, kind, walk
from .ctype import (
    ARRAY_TYPES,
    CHARS,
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
    FIXED,
    Address,
    Array,
    Callback,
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


def wrapper_target(macro) -> tuple[str, int] | None:
    """The function and its number of parameters, if a function-like macro only calls it with its own."""
    tokens = body(macro)
    if tokens[:1] != ["("] or ")" not in tokens:
        return None
    close = tokens.index(")")
    params, rest = tokens[1:close], tokens[close + 1 :]
    name = r"[A-Za-z_]\w*"
    if (params and len(params) % 2 == 0) or any(t != "," for t in params[1::2]):
        return None
    if len(rest) < 3 or rest[1] != "(" or rest[-1] != ")" or rest[2:-1] != params:
        return None
    names = params[::2]
    if len(set(names)) != len(names) or not all(re.fullmatch(name, p) for p in names):
        return None
    return (rest[0], len(names)) if re.fullmatch(name, rest[0]) else None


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


# How a report calls what is left out. Any other is a typedef.
DECLARATIONS = {K.FUNCTION_DECL: "function", K.VAR_DECL: "variable", K.STRUCT_DECL: "struct", K.UNION_DECL: "union"}
WRAPPABLE = {"global variable", "returns a function pointer", "pointer to a function pointer"}

# Where libraries put their headers. Debian keeps some, like curl's, in a folder of the processor.
FOLDERS = ("/usr/include", "/usr/include/*-linux-gnu", "/usr/local/include", "/opt/homebrew/include")


def elsewhere(header: str) -> str | None:
    """The same header in another of FOLDERS, for `zlib.h` or `/usr/include/curl/curl.h`."""
    name = header.removeprefix("/usr/include/").lstrip("/")
    return next((p for d in FOLDERS for p in sorted(glob.glob(f"{d}/{glob.escape(name)}")) if os.path.isfile(p)), None)


def enum_param_type(t) -> str | None:
    """C name of an enum parameter type, including typedefs and anonymous enums."""
    canonical = t.get_canonical()
    if canonical.kind != T.ENUM:
        return None
    tag = canonical.get_declaration().spelling
    if tag:
        return f"enum {tag}"
    declared = t.get_declaration()
    if declared.kind == K.TYPEDEF_DECL and declared.spelling:
        return f"enum {declared.spelling}"
    return "anonymous enum"


def attributes(c, name: str) -> list[list[str]]:
    """The arguments, as tokens, of each attribute of this name. In a macro they may be names that say nothing here."""
    found = ([t.spelling for t in a.get_tokens()] for a in c.get_children() if a.kind.is_attribute())
    words = [w for w in found if w and w[0].strip("_") == name]
    return [list(itertools.takewhile(lambda x: x != ")", w[2:])) if w[1:2] == ["("] else [] for w in words]


def must_use_note(c) -> list[str]:
    """What `warn_unused_result` and `[[nodiscard]]` ask for, also through a macro, with the message if it is plain."""
    if not any(a.kind == K.WARN_UNUSED_RESULT_ATTR for a in c.get_children()):
        return []
    said = [w for name in ("warn_unused_result", "nodiscard") for words in attributes(c, name) for w in words]
    message = "".join(w[1:-1] for w in said if w.startswith('"')).strip().rstrip(".")
    return [f"The result must be used: {message}." if message and "\\" not in message else "The result must be used."]


def noreturn_note(c) -> list[str]:
    """What `noreturn`, `_Noreturn` and `[[noreturn]]` ask for, also through a macro."""
    words = [t.spelling for a in c.get_children() if a.kind.is_attribute() for t in a.get_tokens()]
    words += [t.spelling for t in itertools.takewhile(lambda t: t.spelling != c.spelling, c.get_tokens())]
    return ["Does not return."] if any(w in ("noreturn", "_Noreturn", "__noreturn__") for w in words) else []


def nonnull_notes(c, parameters: list, given: list[str]) -> list[str]:
    """The pointers and the result that `nonnull` or `_Nonnull` says must not be null."""
    marked = set()
    for words in attributes(c, "nonnull"):  # without numbers, all of them
        numbers = [int(w) for w in words if w.isdigit()]
        if all(w == "," or w.isdigit() for w in words):
            marked |= set(numbers or range(1, len(parameters) + 1))
    notes = []
    for i, (p, name) in enumerate(zip(parameters, given, strict=True), 1):
        own = attributes(p, "nonnull") or any(t.spelling == "_Nonnull" for t in p.get_tokens())
        if (own or i in marked) and p.type.get_canonical().kind in (T.POINTER, *ARRAY_TYPES):
            notes.append(f"`{name}` must not be null.")
    if c.result_type.get_canonical().kind in (T.POINTER, *ARRAY_TYPES):
        words, depth = [], 0  # only the tokens of this declarator, not of one before it
        for t in itertools.takewhile(lambda t: t.spelling != c.spelling, c.get_tokens()):
            depth += (t.spelling == "(") - (t.spelling == ")")
            words = [] if depth == 0 and t.spelling == "," else [*words, t.spelling]
        if attributes(c, "returns_nonnull") or "_Nonnull" in itertools.takewhile(lambda w: w != "*", reversed(words)):
            notes.append("The result is never null.")
    return notes


def parameter_note(name: str, t) -> str | None:
    """What C says of a parameter and its type in Blood does not: the enum, or how many elements the array has."""
    if enum := enum_param_type(t):
        return f"`{name}` is an `{enum}`."
    c = t.get_canonical()
    if c.kind != T.CONSTANTARRAY or is_va_list(t):
        return None
    count, least = c.element_count, re.search(r"\[[^\]]*\bstatic\b", t.spelling)
    if count < 2 and not least:  # as `mpz_t`, which only stands for a pointer to one
        return None
    elements = "1 element" if count == 1 else f"{count} elements"
    return f"`{name}` needs at least {elements}." if least else f"C declares `{name}` with {elements}."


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
        std: str | None = None,
    ):
        if not os.path.isfile(header):
            fix = "pass the path of an existing C header, such as " + (elsewhere(header) or "/usr/include/zlib.h")
            raise Failure("header not found", fix, [header])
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
        if std:  # the standard of its language, such as `c++20`
            self.cflags.append(f"-std={std}")  # the C that evaluates constants reads it too
        self.lib = Library()
        self.implicit: set[tuple[str, int, int]] = set()  # file, line and column of each implicit int
        suffix = os.path.splitext(self.header)[1]
        self.language = LANGUAGES.get(suffix) or LANGUAGES.get(suffix.lower(), "c")  # `.C` is C++, and `.c` is C
        try:
            self.tu = self.parse()
        except cindex.TranslationUnitLoadError as e:
            if not std:
                raise
            fix = "pass a --std of the language of the file: C++ is read from .cpp, .cc or .hpp"
            raise Failure("clang could not parse the header", fix, [f"--std={std}: {e}"]) from e
        self.top = self.global_scope()
        self.typedefs: dict[str, str] = {}  # struct USR -> typedef name
        self.aliased: dict[str, str] = {}  # typedef name of a struct -> its USR
        self.lent: set[str] = set()  # USRs of structs that C hands out by pointer
        self.symbols: dict[str, str] = {}  # function -> linker symbol, which a redeclaration may change
        self.anonymous: dict[int, str] = {}  # hash of a record without a name -> the name given to it
        self.fields: dict[int, tuple] = {}  # hash of a C field -> the doc key of where it ended up
        self.taken: set[str] = set()  # names that C declares, which a given name must avoid
        self.outside: set[int] = set()  # hashes of the same declarations, unlike what is inside a parameter list
        self.linked: set[str] = set()  # names and symbols of every function and variable
        self.named: dict[tuple, str] = {}  # (is a typedef, C name) of a record -> its name in Blood
        self.records: dict[str, str] = {}  # record USR -> the same, for its comments
        self.aliases: set[str] = set()  # every typedef name
        self.macros: dict = {}  # name -> its last definition
        self.parameter_notes: dict[str, list[str]] = {}  # function -> doc lines
        self.alias_names: set[str] = set()  # function aliases from macros
        self.scan()
        self.lib.macros = set(self.macros)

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
        implicit = [d for d in errors if "defaults to 'int'" in str(d)]
        self.implicit |= {
            (d.location.file.name, d.location.line, d.location.column) for d in implicit if d.location.file
        }
        bad = [str(d) for d in errors if d not in implicit]
        if bad:
            text = "\n".join(bad)
            if re.search(r"type name '(namespace|class|template|using)'|error: '\w+' file not found", text):
                fix = "this is a C++ header: pass a C one, or to `check`, a .cpp file that includes it"
            elif "file not found" in text:
                fix = "pass the missing folders with -I, or --pkg-config NAME if pkg-config knows the library"
            elif match := re.search(r"unknown type name '([^']+)'", text):
                unknown = match.group(1)
                known = {
                    "size_t": "stddef.h",
                    "ptrdiff_t": "stddef.h",
                    "wchar_t": "stddef.h",
                    "uid_t": "sys/types.h",
                    "gid_t": "sys/types.h",
                    "pid_t": "sys/types.h",
                    "off_t": "sys/types.h",
                    "ssize_t": "sys/types.h",
                    "FILE": "stdio.h",
                }.get(unknown)
                if known:
                    fix = f"include the header that declares {unknown} first, for example --include {known}"
                else:
                    fix = (
                        f"pass the header that declares {unknown} with --include HEADER, "
                        "or use -I with the folder of the library"
                    )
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
        excluded = {p for p in self.exclude if fnmatch.fnmatchcase(c.spelling, p)}
        self.excluded_used |= excluded
        found = set() if excluded else {p for p in self.allow if fnmatch.fnmatchcase(c.spelling, p)}
        self.used |= found
        if excluded or self.allow:
            return bool(found)
        return c.location.file is not None and c.location.file.name == self.header

    def left_out(self) -> list[str]:
        """Without --allow: the functions of the headers of the same library that this one includes."""
        folder, name = os.path.split(self.header)
        if any(fnmatch.fnmatchcase(folder, d) for d in FOLDERS) or folder.endswith("/usr/include"):
            folder = os.path.join(folder, os.path.splitext(name)[0])  # the rest there is of other libraries
        functions = [c for c in self.top if c.kind == K.FUNCTION_DECL and c.location.file]
        bound = {c.spelling for c in functions if self.allowed(c)}
        near = dict.fromkeys(c.spelling for c in functions if c.location.file.name.startswith(folder + os.sep))
        skipped = [n for n in near if n not in bound and not any(fnmatch.fnmatchcase(n, p) for p in self.exclude)]
        return [] if self.allow else skipped

    def global_scope(self) -> list:
        """What a C header declares at the top, and in C++ also what is in a namespace or `extern "C"`."""
        if "++" not in self.language:
            return list(self.tu.cursor.get_children())
        found = [c for c in walk(self.tu.cursor.get_children(), SCOPES) if kind(c) not in (None, *SCOPES)]
        # Any other function has a mangled name, which Blood does not write.
        return [c for c in found if c.kind != K.FUNCTION_DECL or target.symbol(c.mangled_name) == c.spelling]

    def scan(self):
        # Every global declaration, including the tags and constants declared inside records.
        for c in walk(self.tu.cursor.get_children(), (*RECORDS, K.ENUM_DECL)):
            self.taken.add(c.spelling)
            self.outside.add(c.hash)
        heads = Counter()  # struct USR -> how many structs start with it
        for c in self.top:
            if c.kind in (K.FUNCTION_DECL, K.VAR_DECL):
                self.linked.update((c.spelling, target.symbol(c.mangled_name) or c.spelling))
            elif c.kind == K.MACRO_DEFINITION:
                self.macros[c.spelling] = c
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
                    with contextlib.suppress(ValueError):  # a type that this libclang does not know: `_Float16`
                        if (p := pointers.pointee(t)) and not read_only(t):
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
        full = d.get_definition()
        if full and full.hash not in self.outside and self.language == "c":
            raise Skip("anonymous struct")  # defined in a parameter list, so its name means nothing outside
        lib = self.lib
        typedef = self.typedefs.get(d.get_usr())
        name = c_name = typedef or d.spelling
        anonymous = not name or bool(names.unwritable(name))
        if anonymous:
            if d.hash in self.anonymous:  # not the USR: two unions in the same struct may share it
                return self.anonymous[d.hash]
            if not path:
                raise Skip("anonymous struct")
            name = "_".join(path)
            name = self.type_name(name, name in self.taken)
            if why := names.unwritable(name):
                raise Skip(why)
        else:
            # Not by USR: a `struct S` first seen in a prototype has its own, and is bound as one type.
            if (key := (bool(typedef), name)) not in self.named:
                # `struct Foo` yields to a `typedef struct Bar Foo`, which C code writes without `struct`.
                usr = d.get_usr()
                self.named[key] = self.type_name(name, not typedef and self.aliased.get(name, usr) != usr)
            name = self.records[d.get_usr()] = self.named[key]
            if name in lib.structs or name in lib.opaque:
                return name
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
            self.skip(full, e, c_name or name, effect="opaque, usable only behind a pointer")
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
            if why := names.unwritable(field):
                raise Skip(why)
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
        if c.get_address_space():  # such as `__seg_gs`, which Blood would read as plain memory
            raise Skip(f"type {p.spelling}")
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
            return Address() if in_struct and not c.get_pointee().get_address_space() else self.pointer(t)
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
        return Callback(args, None if r.get_canonical().kind == T.VOID else self.nested(r), wrap.typeof(f))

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

    def enums(self) -> list:
        """Also the enums declared inside structs, which are global in C."""
        found = walk(self.tu.cursor.get_children(), RECORDS)
        return [c for c in found if kind(c) == K.ENUM_DECL and c.is_definition()]

    def constants(self, macros: dict):
        """Enum constants, and the object-like macros that are still defined after the header."""
        enumerators = [
            (e, c.enum_type)
            for c in self.enums()
            for e in c.get_children()
            if kind(e) == K.ENUM_CONSTANT_DECL and self.allowed(e)
        ]
        names = [*macros, *(e.spelling for e, _ in enumerators)]
        defined = probes.defined(self.header, self.cflags, list(dict.fromkeys(names)))
        function_like = cindex.conf.lib.clang_Cursor_isMacroFunctionLike
        widths = {}  # enumerator -> (its kind, the bits of its enum)
        for e, t in enumerators:
            name, macro = e.spelling, self.macros.get(e.spelling)
            itself = ([name], ["(", name, ")"])
            if name in defined and macro and not function_like(macro) and body(macro) not in itself:
                macros[name] = macro  # C code gets the macro, not the enum constant
                continue
            width = INTS.get(t.get_canonical().kind)
            if not width:
                self.skip(e, Skip(f"type {t.spelling}"), kind="enum")
                continue
            # Not `enum_value`: libclang may be another version than clang, which `__clang_major__` tells.
            macros[name] = e  # the declaration behind each value, including the enum constants
            widths[name] = FIXED.get(width, width), 1 if width == "bool" else 8 * t.get_canonical().get_size()
        values, brackets, wrappers = [*widths], {}, []
        for name, macro in macros.items():
            if name not in defined or name in widths or name in self.seen:  # a macro may shadow a real function
                continue
            if function_like(macro):
                if found := wrapper_target(macro):
                    wrappers.append((name, *found))
                else:
                    self.skip(macro, Skip("function-like macro"), kind="macro")
            elif len(list(macro.get_tokens())) == 1:
                continue
            elif not balanced(name, self.macros, brackets):
                self.skip(macro, Skip("not a value"), kind="macro")  # it would break the lines after it in C
            else:
                values.append(name)
        constants, rejected = probes.evaluate_constants(self.header, self.cflags, values)
        calls = {n for n, m in self.macros.items() if function_like(m)}
        aliases = self.function_aliases([n for n, why in rejected.items() if why == "function alias"], calls, wrappers)
        for name in aliases:
            rejected.pop(name, None)
        for name, _, _ in wrappers:
            if name not in aliases:
                self.skip(macros[name], Skip("function-like macro"), kind="macro")
        for name, why in rejected.items():
            self.skip(macros[name], why, kind="enum" if name in widths else "macro")
        for c in constants:
            if why := omission(c):
                self.skip(macros[c.name], why, kind="macro")
            if c.name in widths:  # C may give it another type than that of the enum
                c.kind, bits = widths[c.name]
                value = c.value % (1 << bits)
                c.value = value - (value >> (bits - 1) << bits if c.kind.startswith("i") else 0)
        self.lib.constants += constants

    def function_aliases(self, macros: list[str], calls: set[str], wrappers: list | tuple = ()) -> list[str]:
        """Bind the macros that only rename a function, as `#define EVP_MD_size EVP_MD_get_size` does."""
        # A wrapped one gives the alias its wrapper symbol, without a second wrapper of its own.
        # Not one that a function-like macro covers: in C, a call of the alias would run the macro.
        bound = {f.name: f for f in self.lib.functions if f.name not in calls}
        if not macros and not wrappers:
            return []
        source = f'#include "{self.header}"\n' + "".join(f'"{n}" {n}\n' for n in macros)
        text = probes.preprocess(source, self.cflags) if macros else ""
        lines = re.findall(r'^"(\w+)" (\w+)$', text, re.M | re.ASCII)
        found = [(name, bound[target]) for name, target in lines if target in bound]
        found += [(n, bound[t]) for n, t, c in wrappers if t in bound and len(bound[t].params) == c]
        # `variadic` is the C name that `verify` asks clang for: it #undefs every macro first.
        self.lib.functions += [replace(f, name=name, variadic=f.name, body="") for name, f in found]
        self.alias_names.update(name for name, _ in found)
        return [name for name, _ in found]

    def variable(self, c):
        """A function that reads a global variable, and one that writes it unless it is const."""
        t = c.type.get_canonical()
        try:
            element, sizes = t.element_type if t.kind in ARRAY_TYPES else None, ""
            if element and element.get_canonical().kind in ARRAY_TYPES:
                element, sizes = innermost(t)
            if names.unwritable(f"set_{c.spelling}"):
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
            self.skip(c, e)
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
            self.skip(c, e, name)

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

    def variants(self, f: Function, c) -> list[Function]:
        """One function for each shape of the call that the user wants: Blood declares the arguments after `...`."""
        found = []
        for shape in self.shapes[f.name]:
            name = "_".join([f.name, *shape])
            if name in self.taken or any(x.name == name for x in self.lib.functions):
                self.skip(c, Skip("the name is taken"), name)
                continue
            if names.unwritable(name):
                self.skip(c, Skip("symbol that Blood cannot write"), name)
                continue
            used = {p.name for p in f.params}
            more = names.unique([f"arg{i}" for i in range(len(shape))], used)
            extra = [Param(n, *VARIADIC[t]) for n, t in zip(more, shape, strict=True)]
            found.append(Function(name, f.symbol, [*f.params, *extra], f.result, variadic=f.name, fixed=len(f.params)))
        return found

    def drop(self, functions: list[Function], why: str):
        for f in functions:
            self.lib.functions.remove(f)
            self.skip(self.seen[f.variable or f.name], why, f.name)

    def skip(self, c, why, name=None, kind=None, **entry):
        loc, why = c.location, str(why)
        entry.update(name=name or c.spelling, kind=kind or DECLARATIONS.get(c.kind, "typedef"), why=why)
        entry.update(file=loc.file and loc.file.name, line=loc.file and loc.line)
        if why in ("static inline", "variadic") and c.storage_class == cindex.StorageClass.STATIC:
            if c.type.kind == T.FUNCTIONPROTO and c.type.is_function_variadic():
                entry["fix"] = "write a C function with a fixed signature"
            elif c.get_definition():
                entry["fix"] = "--wrap"
        elif not self.package and why in WRAPPABLE:
            entry["fix"] = "--wrap"
        elif why == "variadic":
            entry["fix"] = f"--variadic '{c.spelling}=TYPE,...'"
        elif why == "function alias":
            entry["fix"] = "use --allow for both names if the target is in an included header"
        elif why == "function-like macro":
            entry["fix"] = "write a C function that calls the macro"
        self.lib.skipped.append(entry)

    def read(self, docs: bool = True) -> Library:
        if self.language != "c":
            raise Failure("not a C header", "only `check` reads C++ and Objective-C", [self.header])
        self.cflags += ["-Wno-implicit-int"] if self.implicit else []
        lib = self.lib
        self.seen, macros, variables = {}, {}, []
        for c in self.top:
            name = c.spelling
            tag = c.kind in (K.STRUCT_DECL, K.UNION_DECL)  # tags are a namespace of their own in C
            if not name or "(" in name or not self.allowed(c) or (name in self.seen and not tag):
                continue
            try:
                if c.location.file and (c.location.file.name, c.location.line, c.location.column) in self.implicit:
                    raise Skip("implicit int")
                if c.kind == K.FUNCTION_DECL:
                    self.seen[name] = c
                    symbol, static = self.symbols[name], c.storage_class == cindex.StorageClass.STATIC
                    if static and not (self.package and c.get_definition()):
                        raise Skip("static inline")
                    if c.type.kind != T.FUNCTIONPROTO:
                        raise Skip("no prototype")
                    if variadic := c.type.is_function_variadic():
                        self.matched.add(name)
                    elif name in self.shapes:
                        raise Failure("--variadic cannot apply here", "the function has no `...`", [name])
                    reasons = (
                        (Skip("variadic"), variadic and name not in self.shapes),
                        (Skip("inline"), not static and c.get_definition()),
                        # The library does not export a hidden one.
                        (Skip("hidden symbol"), not static and cindex.conf.lib.clang_getCursorVisibility(c) == 1),
                        (Skip("unavailable"), c.availability == cindex.AvailabilityKind.NOT_AVAILABLE),
                        (Skip("Blood has its own function with this symbol"), not static and symbol in names.RUNTIME),
                        (Skip("calling convention"), not static and not c_convention(c.type.get_canonical())),
                        (Skip("symbol without the _ prefix"), symbol is None),
                    )
                    if why := next((why for why, holds in reasons if holds), None):
                        raise why
                    d = c.get_definition() if static else c  # a prototype may leave the parameters unnamed
                    f = Function(name, symbol, pointers.params(self, d), self.result(c.result_type))
                    arguments = list(d.get_arguments())
                    given = names.parameters([a.spelling for a in arguments])
                    notes = [note for x, a in zip(given, arguments, strict=True) if (note := parameter_note(x, a.type))]
                    notes += nonnull_notes(c, arguments, given) + must_use_note(c) + noreturn_note(c)
                    if notes:
                        self.parameter_notes[name] = notes
                    if static or isinstance(f.result, Callback) or any(p.how == "out_callback" for p in f.params):
                        if name in self.shapes:  # a wrapper cannot pass on `...`
                            raise Skip("variadic function that needs a wrapper")
                        wrap.function(self.package, d, f, self.taken)
                    # `__asm__` can give any string; Blood takes less, and a quote would end the literal.
                    if names.unwritable(name) or not re.fullmatch(r"[A-Za-z_][\w.]*", f.symbol, re.ASCII):
                        raise Skip("symbol that Blood cannot write")
                    lib.functions += self.variants(f, c) if name in self.shapes else [f]
                elif (tag and c.is_definition()) or (
                    c.kind == K.TYPEDEF_DECL
                    and c.underlying_typedef_type.get_canonical().kind == T.RECORD
                    and not is_va_list(c.underlying_typedef_type)  # a struct on arm64 Linux, an array on x86-64
                ):
                    self.record(c.type)
                elif c.kind == K.VAR_DECL:
                    self.seen[name] = c
                    if not self.package:
                        raise Skip("global variable")
                    variables.append(c)
                elif c.kind == K.MACRO_DEFINITION:
                    macros[name] = self.macros[name]  # the last definition counts, even in an included header
            except Skip as e:
                self.skip(c, e)
        for c in variables:
            self.variable(c)
        if unused := [x for x in self.shapes if x not in self.matched]:
            fix = "write its name as in the header, and pass it to --allow too if an included header declares it"
            raise Failure("no variadic function for --variadic", fix, unused)
        if unused := [x for x, _ in self.overrides if x not in self.matched]:
            fix = "write function.parameter as in bindings.blood, without r#; * matches any text"
            wanted = [x.rpartition(".")[0] for x in unused]
            for f in lib.functions:
                given = [p.name for p in f.params if p.how not in ("value", "move")]
                if given and any(fnmatch.fnmatchcase(f.name, x) for x in wanted):
                    unused.append(f"the pointers of {f.name} are {', '.join(given)}")
            raise Failure("no parameter matches --pointer or --array", fix, unused[:10])
        self.compile_wrappers()
        # Not the names of macros: `(f)` would be what `#define f g` says.
        plain = [f for f in lib.functions if not (f.body or f.variadic or f.name in lib.macros)]
        test = "sizeof(&({x}))"  # an overloaded function has no one address
        usable = set(probes.compiling(self.header, self.cflags, [f.name for f in plain], test))
        self.drop([f for f in plain if f.name not in usable], "name that C cannot refer to")
        self.constants(macros)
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
                if lines := self.parameter_notes.get(f.name):
                    doc = lib.docs.get(("function", f.name))
                    extra = "\n".join(lines)
                    lib.docs["function", f.name] = f"{doc}\n{extra}" if doc else extra
                if f.variadic and (doc := lib.docs.get(("function", f.variadic))):
                    more = f"\nThis is another name for {f.variadic}." if f.name in self.alias_names else ""
                    lib.docs["function", f.name] = doc + more
        return lib
