"""Everything that depends on Blood: its syntax, its package files and its command line.

The language changes often. A new Blood release should only need changes in this module.
"""

import json
import pathlib
import re
import subprocess
import tempfile

from . import abi, probes
from .model import Address, Array, Callback, CString, Failure, Library, Pointer, Record, Scalar, Void

# `enum Keyword` in compiler/syntax/parse/token/kinds.blood
KEYWORDS = frozenset(
    """namespace priv fn struct enum const test requires ensures view mut move let if else match loop for recur continue
    while return break region self Self true false""".split()
)
# Names that a C struct or constant cannot have in the bindings. It gets a trailing underscore.
TAKEN = frozenset(
    """Address C Option String Substring Vec bool buf dyn f16 f32 f64 i8 i16 i32 i64 i128 simd std str u8 u16 u32 u64
    u128 all assert fail fork provide quote race race_ok scope try with_timeout""".split()
)

SCALARS = {
    "long": "std.ffi.CLong",
    "ulong": "std.ffi.CULong",
    "size_t": "std.ffi.CSize",
    "ssize_t": "std.ffi.CSsize",
    "off_t": "std.ffi.COff",
}
CONVERSIONS = {
    "long": ".to_i64()",
    "ulong": ".to_u64()",
    "size_t": ".to_u64()",
    "ssize_t": ".to_i64()",
    "off_t": ".to_i64()",
    "address": ".raw()",
}

# Param.how -> (passed with @ptr, mode keyword, type template)
PARAMS = {
    "value": (False, "", "{}"),
    "move": (False, "move ", "{}"),
    "nullable": (False, "", "Option<{}>"),
    "out": (False, "mut ", "Option<{}>"),  # without Option, Blood aborts when C leaves NULL
    "bytes": (True, "", "Option<[u8]>"),
    "mut_bytes": (True, "mut ", "[u8]"),
    "void_pointer": (False, "", "Option<std.ffi.MutPtr<()>>"),
    "slice": (True, "", "Option<[{}]>"),
    "mut_slice": (True, "mut ", "[{}]"),
}

ADDRESS = """/// A C pointer stored inside a struct. Blood refuses to lend C a struct that holds typed pointers.
@repr(C) @derive(Copy)
pub struct Address { priv bits: u64 }
pub fn Address.null() -> Address { Address { bits: 0 } }
pub fn Address.of<T>(p: std.ffi.MutPtr<T>) -> Address { Address { bits: p.raw() } }
pub fn Address.raw(a: Address) -> u64 { a.bits }
"""


def valid_name(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII)) and name not in KEYWORDS | TAKEN


def ident(name: str) -> str:
    return "r#" + name if name in KEYWORDS else name


def top_level(name: str) -> str:
    return name + "_" if name in TAKEN else ident(name)


def type_text(t) -> str:
    match t:
        case Scalar():
            return SCALARS.get(t.kind, t.kind)
        case Array():
            return f"[{type_text(t.element)}; {t.count}]"
        case Record():
            return top_level(t.name)
        case Void():
            return "()"
        case Address():
            return "Address"
        case CString():
            return "std.ffi.CStr"
        case Pointer():
            return f"std.ffi.{'Ptr' if t.const else 'MutPtr'}<{type_text(t.target)}>"
        case Callback():
            # Without Option, Blood aborts when C passes NULL.
            args = ", ".join(("move " if isinstance(a, Record) else "") + result_text(a) for a in t.args)
            result = "" if t.result is None else f" -> {result_text(t.result)}"
            return f"Option<std.ffi.CFn<fn({args}){result}>>"
    raise TypeError(t)


def result_text(t) -> str:
    return f"Option<{type_text(t)}>" if isinstance(t, (Pointer, CString)) else type_text(t)


def signature(function):
    """[(passed with @ptr, mode, name, type)] and the return clause."""
    params = []
    for i, p in enumerate(function.params):
        # `C` would hide the service of the same name.
        name = ident(p.name if p.name not in ("", "_", "C") else f"arg{i}_")
        flat, mode, template = PARAMS[p.how]
        params.append((flat, mode, name, template.format(type_text(p.type) if p.type else "")))
    r = function.result
    if r is None:
        return params, ""
    return params, f" -> {result_text(r)}"


def constants(lib: Library):
    """Constant declarations, plus the constants that Blood cannot spell."""
    lines, skipped = [], []
    for c in lib.constants:
        if c.kind == "string":
            if all(32 <= x < 127 and x not in b'"\\$' for x in c.value):
                lines.append(f'pub const {top_level(c.name)}: str = "{c.value.decode()}"')
            else:
                skipped.append({"name": c.name, "kind": "macro", "why": "string with special characters"})
        else:
            lines.append(f"pub const {top_level(c.name)}: {c.kind} = {c.value}")
    return lines, skipped


def bindings(head: str, lib: Library, constant_lines: list[str]) -> str:
    out = [head + ADDRESS]
    for name in lib.opaque:
        out.append(
            f"/// Opaque C type: only used behind a pointer.\n@repr(C) @derive(Copy)\n"
            f"pub struct {top_level(name)} {{ priv opaque: u8 }}\n"
        )
    for s in lib.structs.values():
        fields = "\n".join(f"    pub {ident(f)}: {type_text(t)}" for f, t in s.fields)
        out.append(f"@repr(C) @derive(Copy)\npub struct {top_level(s.name)} {{\n{fields}\n}}\n")
    out += constant_lines
    if not lib.functions:  # Blood rejects an empty service
        return "\n".join(out) + "\n"
    out.append("\npub extern service C {")
    for f in lib.functions:
        params, result = signature(f)
        text = ", ".join(f"{'@ptr ' if flat else ''}{mode}{n}: {t}" for flat, mode, n, t in params)
        out.append(f'    fn {ident(f.name)}({text}){result} = "{f.symbol}"')
    out.append("}\n")
    return "\n".join(out)


def zero(lib: Library, t) -> str:
    """Any valid value of a type. The calls that use it are compiled but never run."""
    match t:
        case Array():
            return "[" + ", ".join([zero(lib, t.element)] * t.count) + "]"
        case Record():
            fields = ", ".join(f"{ident(f)}: {zero(lib, x)}" for f, x in lib.structs[t.name].fields)
            return f"{top_level(t.name)} {{ {fields} }}"
        case Address():
            return "Address.null()"
        case Scalar() if t.kind in SCALARS:
            return f"{SCALARS[t.kind]}.from_{'u' if t.kind in ('ulong', 'size_t') else 'i'}64(0)"
        case Scalar():
            return {"bool": "false", "f32": "0.0", "f64": "0.0"}.get(t.kind, "0")
    raise TypeError(t)


def calls(head: str, lib: Library) -> str:
    """A program that calls every function: Blood ignores the signature of one that nobody calls."""
    out = [head]
    for i, f in enumerate(lib.functions):
        lines, args = [], []
        params, result = signature(f)
        for j, (p, (_, mode, _, text)) in enumerate(zip(f.params, params, strict=True)):
            if p.how in ("mut_slice", "mut_bytes"):
                text, value = f"Vec<{text[1:-1]}>", f"[{zero(lib, p.type) if p.type else 0}]"
            else:
                value = ".None" if text.startswith("Option<") else zero(lib, p.type)
            lines.append(f"    let a{j}: {text} = {value}")
            args.append(f"{mode}a{j}")
        # The explicit type matters: some different types return in the same way.
        kept = f"let _r: {result.removeprefix(' -> ')} = " if result else ""
        lines.append(f"    {kept}C.{ident(f.name)}({', '.join(args)})")
        out.append(f"fn call_{i}() needs {{ C }} {{\n" + "\n".join(lines) + "\n}")
    if not lib.functions:
        return head
    body = "\n".join(f"        call_{i}()" for i in range(len(lib.functions)))
    return "\n".join(out) + f"\npub fn main() {{\n    provide {{ C }} {{\n{body}\n    }}\n}}\n"


def layout_tests(head: str, lib: Library) -> str:
    service, tests = [], []
    for s in lib.structs.values():
        checks, rounds = [], 1
        for path, t, value in probes.leaves(lib.structs, s):
            kind = getattr(t, "kind", "address")
            member = "".join(f"[{p}]" if isinstance(p, int) else f".{ident(p)}" for p in path)
            if kind == "bool":
                want, rounds = f"((({value} >> round) & 1) == 1)", max(rounds, value.bit_length())
            else:
                want = f"{value}.0" if kind in ("f32", "f64") else str(value)
            # The explicit type matters: a wider field could read its extra bytes from padding.
            v = f"v{len(checks)}"
            checks.append(
                f"            let {v}: {type_text(t)} = s{member}\n"
                f"            assert {v}{CONVERSIONS.get(kind, '')} == {want}"
            )
        maker, name = f"make_{s.name}", top_level(s.name)
        service.append(f'    fn {maker}(round: i32) -> {name} = "{probes.MAKER_PREFIX}{s.name}"')
        tests.append(
            f'test "layout of {s.name} matches C" {{\n'
            f"    assert std.mem.size_of<{name}>() == {s.size} && std.mem.align_of<{name}>() == {s.align}\n"
            f"    provide {{ BindgenProbe }} {{\n        for round in 0i32..{rounds}i32 {{\n"
            f"            let s = BindgenProbe.{maker}(round)\n" + "\n".join(checks) + "\n        }\n    }\n}"
        )
    return head + "priv extern service BindgenProbe {\n" + "\n".join(service) + "\n}\n\n" + "\n\n".join(tests) + "\n"


def manifest(name: str, symbols: list[str], link: str) -> str:
    listed = "".join(f'            "{s}"\n' for s in symbols)
    return (
        f'Package {{\n    name: "{name}"\n    src: "src"\n    ffi: Ffi {{\n        symbols: [\n{listed}        ]\n'
        f"        common: Link {{ {link} }}\n    }}\n}}\n"
    )


def heading(name: str, header: str) -> str:
    return f"// Generated by blood-bindgen from {pathlib.Path(header).name}. Do not edit.\nnamespace {name}\n\n"


def package(name: str, header: str, libs: list[str], lib: Library):
    """The package for the user: ({relative path: content}, report)."""
    constant_lines, skipped = constants(lib)
    link = "libs: [" + ", ".join(f'"{x}"' for x in libs) + "]"
    files = {
        "package.blood": manifest(name, [f.symbol for f in lib.functions], link),
        "src/bindings.blood": bindings(heading(name, header), lib, constant_lines),
    }
    report = {
        "ok": True,
        "functions": len(lib.functions),
        "structs": len(lib.structs),
        "opaque": len(lib.opaque),
        "constants": len(constant_lines),
        "skipped": sorted(lib.skipped + skipped, key=lambda s: (s["kind"], s["why"], s["name"])),
    }
    return files, report


def write(folder: pathlib.Path, files: dict[str, str]):
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


# Command line


def run(folder: pathlib.Path, *args: str) -> dict:
    try:
        # Without --db, Blood would keep about 80 MB in ~/.cache for every temporary folder.
        command = ["blood", *args, "--db", f"{folder}/.store"]
        r = subprocess.run(command, cwd=folder, capture_output=True, text=True, errors="replace")
    except FileNotFoundError as e:
        raise Failure("blood is not available", "install Blood and add ~/.blood/bin to PATH", [str(e)]) from e
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = {"ok": False, "message": (r.stderr or r.stdout).strip()}
    out["ok"] = bool(out.get("ok")) and r.returncode == 0
    return out


def stable(text: str) -> str:
    """Drop temporary paths, which change on every run."""
    text = re.sub(r"\s*\(link [^)]*\)", "", text)
    return re.sub(r"/tmp/[^\s:'\")]+", "<tmp>", text).strip()


def problems(out: dict) -> list[str]:
    """Failures from `blood check` or `blood test`, with repeated causes merged."""
    found = [(None, d) for d in out.get("diagnostics", [])]
    found += [(x["name"], x["why"]) for x in out.get("refusals", [])]
    refused = {name for name, _ in found}
    for c in out.get("choices", []):
        seen = c.get("observation") or {}
        if c["name"] not in refused and (c.get("refusal") or seen.get("stop", "Complete") != "Complete"):
            found.append((c["name"], c.get("refusal") or seen.get("detail") or seen["stop"]))
    causes: dict[str, list] = {}
    previous = ""
    for name, why in found:
        why = stable(why if isinstance(why, str) else json.dumps(why))
        previous = previous if why == "same as above" and previous else why
        causes.setdefault(previous, []).extend([name] if name else [])
    lines = []
    for why, names in causes.items():
        more = f" (+{len(names) - 1} more)" if len(names) > 1 else ""
        lines.append(f"{names[0]}{more}: {why}" if names else why)
    return lines[:10] or [stable(out.get("message") or out.get("error") or "blood gave no detail")]


REGENERATE = (
    "run generate again with the header, -I and -D that the library was built with; do not edit "
    "bindings.blood; if it persists, report a blood-bindgen bug"
)


def verify(folder: pathlib.Path, name: str, header: str, cflags: list[str], lib: Library) -> dict:
    """Check the bindings in `folder` against C. Works in a temporary folder and needs no compiled library."""
    source = folder / "src/bindings.blood"
    if not source.is_file():
        raise Failure("bindings not found", "pass the folder that `generate -o` wrote", [str(source)])
    text, head = source.read_text(), heading(name, header)
    with tempfile.TemporaryDirectory(prefix="blood-bindgen-") as tmp:
        layouts, signatures = pathlib.Path(tmp, "layouts"), pathlib.Path(tmp, "signatures")
        if lib.structs:
            # Blood compiles C without our -I and -D, so it gets the preprocessed probe.
            write(
                layouts,
                {
                    "package.blood": manifest(name, [f"{probes.MAKER_PREFIX}*"], 'c_sources: ["native/probe.c"]'),
                    "src/bindings.blood": text.split("\npub extern service C {")[0] + "\n",
                    "src/layout_tests.blood": layout_tests(head, lib),
                    "native/probe.c": probes.preprocess(probes.makers(header, lib.structs), cflags),
                },
            )
            expect("struct layouts differ from C", run(layouts, "test", "--json"))
        write(
            signatures,
            {
                "package.blood": manifest(name, [f.symbol for f in lib.functions], "libs: []"),
                "src/bindings.blood": text,
                "src/calls.blood": calls(head, lib),
            },
        )
        if not lib.functions:
            expect("Blood rejects the bindings", run(signatures, "check", "--format=json"))
        else:
            expect(
                "Blood rejects the bindings",
                run(signatures, "build", f"{name}.main", "--emit", "ir", "-o", f"{tmp}/ir", "--json"),
            )
            ours = "\n".join(p.read_text() for p in sorted(pathlib.Path(tmp, "ir").glob("*.ll")))
            symbols = [f.symbol for f in lib.functions]
            wrong = abi.differences(
                symbols, ours, probes.declarations_ir(header, cflags, [f.name for f in lib.functions])
            )
            if wrong:
                raise Failure("function signatures differ from C", REGENERATE, wrong[:10], code=1)
    return {"ok": True, "structs_checked": len(lib.structs), "functions_checked": len(lib.functions)}


def expect(error: str, out: dict):
    if not out["ok"]:
        raise Failure(error, REGENERATE, problems(out), code=1)
