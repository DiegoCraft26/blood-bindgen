"""action.yml: what its step prints for the pull request."""

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).parent.parent
STEP = ROOT / ".github/action/annotate.py"


def step(folder, bindings, args=""):
    env = {**os.environ, "HEADER": "x.h", "BINDINGS": bindings, "ARGS": args}
    r = subprocess.run([sys.executable, STEP], cwd=folder, env=env, capture_output=True, text=True)
    return r.returncode, r.stdout.splitlines()


def test_a_wrong_declaration_is_marked(tmp_path):
    (tmp_path / "x.h").write_text("#ifdef WITH\nint f(int a);\nint g(int a);\n#endif\n")
    (tmp_path / "my src").mkdir()
    (tmp_path / "my src/x.blood").write_text(
        "extern service L {\n    fn f(a: i64) -> i32\n    fn g(a: i32) -> i32\n    fn h()\n}\n"
    )
    code, lines = step(tmp_path, "'my src'", "-D WITH")
    assert code == 1
    assert lines[0] == "::error file=my src/x.blood,line=2::L.f: a: Blood has i64, C has int"
    assert lines[1].startswith("not checked: L.h (my src/x.blood:4): ")
    assert lines[2:] == ["1 correct, 1 incorrect, 1 unchecked"]


def test_enums_are_named(tmp_path):
    (tmp_path / "x.h").write_text("enum color { RED = 0, GREEN = 2 };\nenum shape { ROUND };\n")
    (tmp_path / "x.blood").write_text("@repr(i32)\npub enum Color { Red = 0, Green = 1 }\npub enum Shape { Round }\n")
    code, lines = step(tmp_path, "x.blood", "--struct 'Color=enum color' --struct 'Shape=enum shape'")
    assert code == 1, lines
    assert lines[0].startswith("::error file=x.blood,line="), lines
    assert lines[0].endswith("::Color: enum Color: Green is 1 in Blood, GREEN is 2 in C"), lines
    assert lines[1].startswith("not checked: Shape (x.blood:"), lines
    assert lines[2:] == ["0 correct, 1 incorrect, 1 unchecked"]


def test_an_error_is_shown(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    code, lines = step(tmp_path, "nothing.blood")
    assert code == 2 and lines[0].startswith("::error::bindings not found. "), lines


def test_a_call_without_a_result_is_an_error(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    for bindings, args, message in (("it's.blood", "", "No closing quotation"), ("x.blood", "--help", "no result")):
        code, lines = step(tmp_path, bindings, args)
        assert code == 2 and lines[0].startswith("::error::") and message in lines[0], lines


def test_python_files_of_the_repository_are_not_imported(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n}\n")
    (tmp_path / "subprocess.py").write_text("raise SystemExit('imported')\n")
    assert step(tmp_path, "x.blood") == (0, ["1 correct, 0 incorrect, 0 unchecked"])
    venv = next(line for line in (ROOT / "action.yml").read_text().splitlines() if "-m venv" in line)
    subprocess.run(["bash", "-c", venv], cwd=tmp_path, env={**os.environ, "RUNNER_TEMP": str(tmp_path)}, check=True)
