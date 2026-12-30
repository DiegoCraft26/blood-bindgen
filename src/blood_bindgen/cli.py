"""Commands: stdout is one JSON object, and the exit code 0 is success, 1 wrong bindings, 2 a bad call or header."""

import argparse
import fnmatch
import importlib
import itertools
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
from collections import Counter
from importlib.metadata import version

from . import blood
from .model import Failure


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Failure("usage error", f"run `{self.prog} --help`", [message])


def arguments(argv):
    parser = Parser(prog="blood-bindgen", description="Generate Blood bindings from a C header and check them.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('blood-bindgen')}")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    many = {"action": "append", "default": []}  # an option that can be repeated

    def preprocessor(p):
        p.add_argument("-I", dest="include", **many, metavar="DIR", help="look for included headers there (repeatable)")
        p.add_argument(
            "-D", dest="define", **many, metavar="X", help="define a macro, as NAME or NAME=VALUE (repeatable)"
        )
        p.add_argument("--include", dest="before", **many, metavar="HEADER", help="include it first (repeatable)")
        p.add_argument("--pkg-config", **many, metavar="NAME", help="take the flags of pkg-config (repeatable)")

    g = commands.add_parser("generate", help="write a Blood package for a C header")
    g.add_argument("header", help="the C header")
    g.add_argument("--name", required=True, help="Blood namespace of the package")
    g.add_argument("--lib", **many, help="library to link (repeatable)")
    g.add_argument("--allow", **many, metavar="GLOB", help="bind only matching names, from any header (repeatable)")
    g.add_argument(
        "--exclude",
        **many,
        metavar="GLOB",
        help="skip matching C names, overriding --allow (repeatable)",
    )
    preprocessor(g)
    fix = many | {"metavar": "FUNCTION.PARAM"}
    g.add_argument("--pointer", **fix, help="pass as C's own pointer (glob, repeatable)")
    g.add_argument("--array", **fix, help="lend as a slice (glob, repeatable)")
    calls = many | {"metavar": "FUNCTION=TYPE,..."}
    g.add_argument("--variadic", **calls, help="bind a variadic function for these arguments (repeatable)")
    g.add_argument("--wrap", action="store_true", help="add C wrappers for static inline functions, variables, ...")
    g.add_argument("--dry-run", action="store_true", help="inspect the JSON report without writing files")
    g.add_argument("--std", help="language standard of HEADER, such as c23")
    g.add_argument("-o", dest="out", metavar="DIR", help="folder of the package to write")
    v = commands.add_parser("verify", help="check a generated package against the C header")
    v.add_argument("dir", help="the folder that `generate -o` wrote")
    v.add_argument("--link", action="store_true", help="also check that the installed library has the functions")
    v.add_argument("-L", dest="folders", **many, metavar="DIR", help="where --link looks for the library (repeatable)")
    c = commands.add_parser("check", help="compare hand-written Blood declarations with the C header")
    c.add_argument("header", help='the C header, or a C++ or Objective-C file with `extern "C"` functions')
    c.add_argument("bindings", nargs="+", metavar="BINDINGS", help="a Blood file, or a folder with them")
    preprocessor(c)
    c.add_argument("--struct", **many, metavar="BLOOD=C", help="pair two structs (repeatable)")
    c.add_argument("--fail-on-unchecked", action="store_true", help="fail if any declaration is unchecked")
    c.add_argument(
        "--allow-unchecked",
        **many,
        metavar="GLOB",
        help="allow matching unchecked names with --fail-on-unchecked (repeatable)",
    )
    c.add_argument("--only", **many, metavar="GLOB", help="check only matching names (repeatable)")
    c.add_argument(
        "--exclude",
        **many,
        metavar="GLOB",
        help="skip matching names, overriding --only (repeatable)",
    )
    c.add_argument(
        "--format", choices=("json", "text", "markdown"), default="json", help="output format (default: json)"
    )
    c.add_argument("-q", "--quiet", action="store_true", help="omit non-error output in text mode")
    c.add_argument("--std", help="language standard of HEADER, such as c++20 or c23")
    return parser.parse_args(argv)


def module(name: str):
    """A module that needs libclang, imported late so that a broken one is reported as JSON."""
    try:
        return importlib.import_module(f".{name}", __package__)
    except ImportError as e:
        raise Failure("libclang is not available", "pip install libclang", [str(e)]) from e


def read(options: dict, docs: bool = True):
    given = [options[k] for k in ("header", "allow", "include", "define", "before")]
    overrides = [options.get(k, []) for k in ("pointer", "array")]
    package = options["name"] if options.get("wrap") else None
    args = (*given, package, *overrides, options.get("variadic", []), options.get("exclude", []))
    reader = module("check").Standard(options["std"], *args) if options.get("std") else module("header").Reader(*args)
    return reader, reader.read(docs)


def pkg_config(a):
    """Add what pkg-config says to -I, -D and --lib, so that `verify` does not need it."""
    names, ignored = a.pkg_config, []
    del a.pkg_config
    if not names:
        return
    try:
        r = subprocess.run(["pkg-config", "--cflags", "--libs", *names], capture_output=True, timeout=60)
    except OSError as e:
        raise Failure("pkg-config is not available", "install it, or pass -I, -D and --lib", [str(e)]) from e
    if r.returncode:
        fix = "check the name with `pkg-config --list-all`, or add its folder to PKG_CONFIG_PATH"
        raise Failure("pkg-config failed", fix, r.stderr.decode(errors="replace").strip().splitlines())
    lists = {"-I": "include", "-D": "define", "-l": "lib", "-include": "before"}
    # It escapes each byte that is not ASCII on its own, so decode after unquoting.
    flags = iter(os.fsdecode(f.encode("latin-1")) for f in shlex.split(r.stdout.decode("latin-1")))
    mine = {d.partition("=")[0] for d in a.define}  # the user's -D wins
    folders = []
    for flag in flags:
        if flag.startswith("-isystem"):
            kind, value = "-I", flag.removeprefix("-isystem") or next(flags, "")
        elif flag in (*lists, "-L"):  # the value is the next word
            kind, value = flag, next(flags, "")
        else:
            kind, value = flag[:2], flag[2:]
        if kind == "-D" and value.partition("=")[0] in mine:
            continue
        if kind == "-L" and hasattr(a, "lib"):
            folders.append(value)
            continue
        given = getattr(a, lists.get(kind, ""), None)
        if kind not in lists or (kind == "-l" and value.startswith(":")):  # Blood takes names, not files
            ignored.append(flag)
        elif given is not None and value not in given:  # `check` links nothing
            setattr(a, lists[kind], [*given, value])
    if not hasattr(a, "lib"):  # `check` links nothing, but what changes how C compiles still counts
        ignored = [f for f in ignored if f.startswith(("-U", "-idirafter", "-iquote"))]
    if ignored:
        print("blood-bindgen: ignored from pkg-config:", *ignored, file=sys.stderr)
    if folders:
        a.folders = list(dict.fromkeys(folders))  # for `verify --link`
        hint = "if Blood does not find the library, set LIBRARY_PATH to these folders of pkg-config:"
        print(f"blood-bindgen: {hint}", os.pathsep.join(a.folders), file=sys.stderr)


def generate(a) -> dict:
    if not blood.valid_name(a.name):
        raise Failure(
            "invalid --name", "use letters, digits and _, not starting with a digit, and no Blood keyword", [a.name]
        )
    if not a.out and not a.dry_run:
        raise Failure(
            "usage error",
            "run `blood-bindgen generate --help`",
            ["the following arguments are required: -o"],
        )
    pkg_config(a)
    options = {k: v for k, v in vars(a).items() if k not in ("command", "out", "dry_run")}
    reader, lib = read(options)
    if not (
        lib.functions or lib.structs or lib.opaque or lib.constants or any(s["kind"] != "macro" for s in lib.skipped)
    ):
        raise Failure(
            "nothing to bind",
            "the declarations may be in an included header: name them with --allow 'prefix*'",
            [reader.header],
        )
    for pattern in dict.fromkeys(a.allow):
        if pattern not in reader.used:
            print(f"blood-bindgen: --allow {pattern!r} matches nothing", file=sys.stderr)
    for pattern in dict.fromkeys(a.exclude):
        if pattern not in reader.excluded_used:
            print(f"blood-bindgen: --exclude {pattern!r} matches nothing", file=sys.stderr)
    if not a.lib and lib.functions:
        print("blood-bindgen: no --lib, so the package links no library (only libc is there)", file=sys.stderr)
    files, report = blood.package(a.name, reader.header, reader.cflags, a.lib, lib)
    files["report.json"] = json.dumps({**report, "options": options}, indent=1) + "\n"
    if not a.dry_run:
        blood.publish(pathlib.Path(a.out), files)
    return {**report, "skipped": dict(Counter(s["kind"] for s in report["skipped"]))}


def verify(a) -> dict:
    folder = pathlib.Path(a.dir)
    try:
        options = json.loads((folder / "report.json").read_text())["options"]
        header = pathlib.Path(options["header"])
        lists = [options[k] for k in ("lib", "allow", "include", "define", "before")]
        lists += [options.get(k, []) for k in ("exclude", "pointer", "array", "variadic", "folders")]
        texts = itertools.chain([options["name"]], *lists)
        if not all(isinstance(x, list) for x in lists) or not all(isinstance(x, str) for x in texts):
            raise TypeError("an option has the wrong type")
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as e:
        fix = "pass the folder that `generate -o` wrote, or run generate again"
        raise Failure("report.json not found or invalid", fix, [str(e)]) from e
    if not header.is_file():
        raise Failure("header not found", "run verify from the folder where you ran generate", [options["header"]])
    reader, lib = read(options, docs=False)
    done = module("verify").verify(folder, options["name"], reader, options["lib"], lib)
    # Blood reads `libs` only to link, so ask here what it would say.
    if bad := [x for x in options["lib"] if ".." in x or not re.fullmatch(r"[\w.+][\w.+-]*", x, re.ASCII)]:
        raise Failure("Blood rejects a --lib", "generate again with the linker name, as z for -lz", bad, code=1)
    if a.link:
        folders = [*a.folders, *options.get("folders", [])]
        done["linked"] = module("verify").link(reader.header, reader.cflags, options["lib"], folders, lib)
    elif a.folders:
        print("blood-bindgen: -L does nothing without --link", file=sys.stderr)
    return done


def entry_name(entry: dict) -> str:
    return entry.get("function") or entry.get("struct") or entry.get("enum") or entry["constant"]


def check(a) -> dict:
    pkg_config(a)
    report = module("check").check(a.header, a.bindings, a.include, a.define, a.before, a.struct, a.std)
    names = [entry_name(entry) for kind in ("correct", "incorrect", "unchecked") for entry in report[kind]]
    for option in ("only", "exclude"):
        for pattern in dict.fromkeys(getattr(a, option)):
            if not any(fnmatch.fnmatchcase(name, pattern) for name in names):
                print(f"blood-bindgen: --{option} {pattern!r} matches nothing", file=sys.stderr)
    if a.only or a.exclude:
        for kind in ("correct", "incorrect", "unchecked"):
            report[kind] = [
                entry
                for entry in report[kind]
                if (not a.only or any(fnmatch.fnmatchcase(entry_name(entry), p) for p in a.only))
                and not any(fnmatch.fnmatchcase(entry_name(entry), p) for p in a.exclude)
            ]
    used: set[str] = set()
    remaining = []
    for entry in report["unchecked"]:
        name = entry_name(entry)
        matched = [p for p in a.allow_unchecked if fnmatch.fnmatchcase(name, p)]
        if matched:
            used.update(matched)
            entry["allowed"] = True
        else:
            remaining.append(entry)
    for pattern in dict.fromkeys(a.allow_unchecked):
        if pattern not in used:
            print(f"blood-bindgen: --allow-unchecked {pattern!r} matches nothing", file=sys.stderr)
    report["ok"] = not report["incorrect"] and not (a.fail_on_unchecked and remaining)
    return report


def say(stream, *lines: str) -> bool:
    """False if nobody can read `stream`: it is closed or full."""
    try:
        print(*lines, sep="\n", file=stream, flush=True)
    except OSError:  # Python would complain again when it flushes at exit
        os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())
        return False
    return True


def format_check_text(report: dict, *, quiet: bool = False, fail_on_unchecked: bool = False) -> list[str]:
    unchecked = (
        [e for e in report["unchecked"] if fail_on_unchecked and not e.get("allowed")] if quiet else report["unchecked"]
    )
    lines = [
        *(f"{e['file']}:{e['line']}: {entry_name(e)}: {'; '.join(e['differences'])}" for e in report["incorrect"]),
        *(
            f"{e['file']}:{e['line']}: {entry_name(e)}: "
            f"{'unchecked, allowed' if e.get('allowed') else 'unchecked'} ({e['why']})"
            for e in unchecked
        ),
    ]
    if not quiet:
        lines.append(", ".join(f"{len(report[k])} {k}" for k in ("correct", "incorrect", "unchecked")))
    return lines


def _md_cell(text: str) -> str:
    return text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def format_check_markdown(report: dict) -> list[str]:
    lines = [
        "### blood-bindgen check",
        "",
        "| Status | Count |",
        "| --- | ---: |",
        *(f"| {k} | {len(report[k])} |" for k in ("correct", "incorrect", "unchecked")),
    ]
    if report["incorrect"]:
        lines += [
            "",
            "| Declaration | Location | Differences |",
            "| --- | --- | --- |",
            *(
                f"| `{_md_cell(entry_name(e))}` | `{_md_cell(e['file'])}:{e['line']}` "
                f"| {_md_cell('; '.join(e['differences']))} |"
                for e in report["incorrect"]
            ),
        ]
    if report["unchecked"]:
        lines += [
            "",
            "| Declaration | Location | Reason |",
            "| --- | --- | --- |",
            *(
                f"| `{_md_cell(entry_name(e))}` | `{_md_cell(e['file'])}:{e['line']}` "
                f"| {_md_cell(e['why'])}{' (allowed)' if e.get('allowed') else ''} |"
                for e in report["unchecked"]
            ),
        ]
    return lines


def main(argv=None):
    code = 0
    fmt = "json"
    quiet = False
    fail_on_unchecked = False
    try:
        a = arguments(argv)
        fmt = getattr(a, "format", "json")
        quiet = getattr(a, "quiet", False)
        fail_on_unchecked = getattr(a, "fail_on_unchecked", False)
        result = {"generate": generate, "verify": verify, "check": check}[a.command](a)
        code = 1 if a.command == "check" and not result["ok"] else 0
    except Failure as e:
        code, result = e.code, {"ok": False, "error": e.error, "details": e.details, "fix": e.fix}
    except KeyboardInterrupt:
        code, result = 130, {"ok": False, "error": "interrupted", "details": [], "fix": "run the command again"}
    except subprocess.TimeoutExpired as e:
        code, result = 2, {"ok": False, "error": "timed out", "details": [str(e)], "fix": "bind less with --allow"}
    except Exception as e:  # the caller always gets JSON
        code, result = (
            2,
            {
                "ok": False,
                "error": "unexpected error",
                "details": [f"{type(e).__name__}: {e}"],
                "fix": "check paths and permissions; otherwise report a blood-bindgen bug",
            },
        )
    if "error" in result:
        say(sys.stderr, f"blood-bindgen: {result['error']}. {result['fix']}", *result["details"])
    if "error" not in result and fmt == "text":
        out_lines = format_check_text(result, quiet=quiet, fail_on_unchecked=fail_on_unchecked)
    elif "error" not in result and fmt == "markdown":
        out_lines = format_check_markdown(result)
    else:
        out_lines = [json.dumps(result)]
    if out_lines and not say(sys.stdout, *out_lines):
        code = code or 2
    sys.exit(code)
