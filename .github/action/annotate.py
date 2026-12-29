"""The step of action.yml: runs `blood-bindgen check`, and marks each wrong declaration in the pull request."""

import json
import os
import shlex
import subprocess
import sys


def escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def annotation(level: str, entry: dict, text: str) -> str:
    # In a property, `:` and `,` have a meaning too.
    file = escape(os.path.relpath(entry["file"])).replace(":", "%3A").replace(",", "%2C")
    return f"::{level} file={file},line={entry['line']}::{escape(text)}"


def name(entry: dict) -> str:
    return entry.get("function") or entry.get("struct") or entry.get("enum") or entry["constant"]


def fail(text: str, code: int = 2):
    print(f"::error::{escape(text)}")
    sys.exit(code)


def main():
    try:
        bindings, options = (shlex.split(os.environ[name]) for name in ("BINDINGS", "ARGS"))
    except ValueError as e:
        fail(f"usage error. {e} in `bindings` or `args`. Quote a name with a quote or a backslash in it")
    command = [sys.executable, "-P", "-m", "blood_bindgen", "check", os.environ["HEADER"], *bindings, *options]
    r = subprocess.run(command, stdout=subprocess.PIPE, text=True)
    if not r.stdout.startswith("{"):  # `--help`, or libclang crashed
        fail(f"blood-bindgen check gave no result (exit code {r.returncode})")
    out = json.loads(r.stdout)
    if "error" in out:
        fail(". ".join([out["error"], *out["details"], out["fix"]]), r.returncode)
    for entry in out["incorrect"]:
        print(annotation("error", entry, f"{name(entry)}: {'; '.join(entry['differences'])}"))
    for entry in out["unchecked"]:
        print(f"not checked: {name(entry)} ({entry['file']}:{entry['line']}): {entry['why']}")
    print(", ".join(f"{len(out[k])} {k}" for k in ("correct", "incorrect", "unchecked")))
    sys.exit(r.returncode)


main()
