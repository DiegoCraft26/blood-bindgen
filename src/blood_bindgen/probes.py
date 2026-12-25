"""The C side: constants are evaluated by C, and struct values are built by C."""

import pathlib
import re
import subprocess
import tempfile

from .model import Array, Constant, Failure, Record

MAKER_PREFIX = "bindgen_make_"
SIGNED = ("i8", "i16", "i32", "i64", "long", "ssize_t", "off_t")

PRINTERS = r"""
#include <stdio.h>
static void bindgen_i32(const char *n, int v) { printf("i32 %s %d\n", n, v); }
static void bindgen_u32(const char *n, unsigned v) { printf("u32 %s %u\n", n, v); }
static void bindgen_i64(const char *n, long long v) { printf("i64 %s %lld\n", n, v); }
static void bindgen_u64(const char *n, unsigned long long v) { printf("u64 %s %llu\n", n, v); }
#define BINDGEN_INTEGER(n, x) { static __typeof__((x) + 0) k = (x); _Generic(k, int: bindgen_i32, \
    unsigned: bindgen_u32, long: bindgen_i64, long long: bindgen_i64, \
    unsigned long: bindgen_u64, unsigned long long: bindgen_u64)(n, k); }
// Only a string literal can initialize an array.
#define BINDGEN_STRING(n, x) { (void)sizeof(x); static const char k[] = x; printf("string %s ", n); \
    for (unsigned long i = 0; i + 1 < sizeof k; i++) printf("%02x", (unsigned char)k[i]); puts(""); }
int main(void) {
"""


def evaluate_constants(header: str, cflags: list[str], names: list[str]):
    """Returns ([Constant], rejected_names). C computes every value and its type."""
    values = {}
    for macro in ("BINDGEN_INTEGER", "BINDGEN_STRING"):
        left = [n for n in names if n not in values]
        for line in print_constants(header, cflags, left, macro).splitlines():
            kind, name, value = (line.split(" ", 2) + [""])[:3]
            values[name] = Constant(name, kind, bytes.fromhex(value) if kind == "string" else int(value))
    return [values[n] for n in names if n in values], [n for n in names if n not in values]


def print_constants(header: str, cflags: list[str], names: list[str], macro: str) -> str:
    """Compile one line per name, drop the lines that fail, and run the rest."""
    head = f'#include "{header}"\n' + PRINTERS
    first_line = head.count("\n")
    with tempfile.TemporaryDirectory() as tmp:
        source, program = pathlib.Path(tmp, "constants.c"), f"{tmp}/constants"
        while names:
            source.write_text(head + "".join(f'{macro}("{n}", {n})\n' for n in names) + "return 0; }\n")
            r = subprocess.run(
                ["clang", "-w", "-ferror-limit=0", *cflags, str(source), "-o", program], capture_output=True, text=True
            )
            if r.returncode == 0:
                return subprocess.run([program], capture_output=True, text=True, check=True).stdout
            bad = {int(m) - first_line - 1 for m in re.findall(r"constants\.c:(\d+):\d+: error", r.stderr)}
            good = [n for i, n in enumerate(names) if i not in bad]
            if len(good) == len(names):
                raise Failure(
                    "could not evaluate constants",
                    "check that the header compiles on its own with clang",
                    r.stderr.replace(tmp, "<tmp>").strip().splitlines()[-10:],
                )
            names = good
    return ""


def fill(size: int, kind: str, k: int) -> int:
    """A value that uses every byte and the sign bit, so a narrower type or a wrong sign cannot match."""
    v = int.from_bytes(bytes([0x81] + list(range(2, size)) + [k])[-size:], "big") if size > 1 else 0x80 + k % 100
    return v - (1 << 8 * size) if kind in SIGNED else v


def has_bool(structs, t) -> bool:
    if isinstance(t, Array):
        return has_bool(structs, t.element)
    if isinstance(t, Record):
        return any(has_bool(structs, x) for _, x in structs[t.name].fields)
    return getattr(t, "kind", "") == "bool"


def leaves(structs, struct):
    """Every checked member of a struct as (path, type, value).

    A path is a list of field names (str) and array indexes (int).
    """
    out, k = [], 0

    def walk(path, t):
        nonlocal k
        if isinstance(t, Array):
            # Every element of a short array; the ends of a long one. Blood traps on a bool that is not 0 or 1.
            whole = t.count <= 8 or has_bool(structs, t.element)
            for i in range(t.count) if whole else (0, t.count - 1):
                walk([*path, i], t.element)
        elif isinstance(t, Record):
            for name, inner in structs[t.name].fields:
                walk([*path, name], inner)
        else:
            k = k % 100 + 1
            kind = getattr(t, "kind", "address")
            # A bool has room for one bit, so it gets the bits of k over several rounds.
            value = k if kind in ("bool", "f32", "f64") else fill(t.size, kind, k)
            out.append((path, t, value))

    for name, t in struct.fields:
        walk([name], t)
    return out


def c_literal(v: int) -> str:
    return f"{v}ull" if v >= 0 else f"({v + 1}ll - 1)"


def makers(header: str, structs) -> str:
    """probe.c: one function per struct that returns it with a distinct value in each member."""
    out = [f'#include "{header}"', "#include <string.h>"]
    for s in structs.values():
        sets = []
        for path, t, value in leaves(structs, s):
            literal = f"(({value} >> round) & 1)" if getattr(t, "kind", "") == "bool" else c_literal(value)
            member = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in path)
            # memcpy, because the member may be const.
            sets.append(
                f"  {{ __typeof__(s{member}) v = (__typeof__(s{member})){literal}; "
                f"memcpy((void *)&s{member}, &v, sizeof v); }}"
            )
        out.append(
            f"{s.c_name} {MAKER_PREFIX}{s.name}(int round) {{\n  {s.c_name} s; memset(&s, 0xAA, sizeof s);\n"
            + "\n".join(sets)
            + "\n  return s;\n}"
        )
    return "\n".join(out) + "\n"


def compile_c(source: str, *args: str) -> str:
    r = subprocess.run(["clang", "-w", *args, "-x", "c", "-", "-o", "-"], input=source, capture_output=True, text=True)
    if r.returncode:
        raise Failure(
            "clang could not compile the checks",
            "check that the header compiles on its own with clang",
            r.stderr.strip().splitlines()[-10:],
        )
    return r.stdout


def preprocess(source: str, cflags: list[str]) -> str:
    return compile_c(source, "-E", "-P", *cflags)


def declarations_ir(header: str, cflags: list[str], names: list[str]) -> str:
    """LLVM IR in which clang declares every function."""
    # A macro may have the name of the function: `#define SDL_memcpy memcpy`.
    undefine = "\n".join(f"#undef {n}" for n in names)
    table = ", ".join(f"(void *){n}" for n in names)
    source = f'#include "{header}"\n{undefine}\nvoid *bindgen_table[] = {{{table}}};\n'
    return compile_c(source, "-S", "-emit-llvm", "-O0", *cflags)
