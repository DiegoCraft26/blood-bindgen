"""action.yml: what its step prints for the pull request."""

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).parent.parent
STEP = ROOT / ".github/action/annotate.py"


def step(folder, bindings, args="", extra_env=None):
    env = {**os.environ, "HEADER": "x.h", "BINDINGS": bindings, "ARGS": args, **(extra_env or {})}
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


def test_step_summary_is_written_when_configured(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\nint g(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn g(a: i32) -> i32\n}\n")
    ok_summary = tmp_path / "ok.md"
    code, _ = step(tmp_path, "x.blood", extra_env={"GITHUB_STEP_SUMMARY": str(ok_summary)})
    assert code == 0
    ok_text = ok_summary.read_text()
    assert "| correct | 2 |" in ok_text
    assert "| incorrect | 0 |" in ok_text
    assert "| unchecked | 0 |" in ok_text
    assert "| Declaration |" not in ok_text

    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i64) -> i32\n    fn h()\n}\n")
    fail_summary = tmp_path / "fail.md"
    code, _ = step(tmp_path, "x.blood", extra_env={"GITHUB_STEP_SUMMARY": str(fail_summary)})
    assert code == 1
    fail_text = fail_summary.read_text()
    assert "| correct | 0 |" in fail_text
    assert "| incorrect | 1 |" in fail_text
    assert "| unchecked | 1 |" in fail_text
    assert "`L.f`" in fail_text and "`x.blood:2`" in fail_text
    assert "| Declaration | Location | Reason |" in fail_text
    assert "`L.h`" in fail_text and "`x.blood:3`" in fail_text

    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n}\n")
    pass_summary = tmp_path / "pass_unchecked.md"
    code, _ = step(tmp_path, "x.blood", extra_env={"GITHUB_STEP_SUMMARY": str(pass_summary)})
    assert code == 0
    pass_text = pass_summary.read_text()
    assert "| Declaration | Location | Reason |" in pass_text
    assert "`L.h`" in pass_text and "`x.blood:3`" in pass_text


def test_warn_on_unchecked_emits_warning_annotations(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n}\n")
    code, lines = step(tmp_path, "x.blood")
    assert code == 0
    assert lines[0].startswith("not checked: L.h ")
    assert not any(line.startswith("::warning ") for line in lines)

    code, lines = step(tmp_path, "x.blood", extra_env={"WARN_ON_UNCHECKED": "TRUE"})
    assert code == 0
    assert lines[0].startswith("::warning file=x.blood,line=3::L.h: "), lines
    assert lines[1] == "1 correct, 0 incorrect, 1 unchecked"


def test_fail_on_unchecked_exits_nonzero(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n}\n")
    assert step(tmp_path, "x.blood")[0] == 0
    code, lines = step(tmp_path, "x.blood", extra_env={"FAIL_ON_UNCHECKED": "true"})
    assert code == 1
    assert lines[0].startswith("::error file=x.blood,line=3::L.h: "), lines
    assert lines[-1] == "1 correct, 0 incorrect, 1 unchecked"

    code, lines = step(tmp_path, "x.blood", "--fail-on-unchecked")
    assert code == 1
    assert lines[0].startswith("::error file=x.blood,line=3::L.h: "), lines
    assert lines[-1] == "1 correct, 0 incorrect, 1 unchecked"


def test_failure_takes_precedence_over_warning(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn h()\n}\n")
    env = {"FAIL_ON_UNCHECKED": "true", "WARN_ON_UNCHECKED": "true"}
    code, lines = step(tmp_path, "x.blood", extra_env=env)
    assert code == 1
    assert lines[0].startswith("::error file=x.blood,line=2::L.h: "), lines
    assert not any(line.startswith("::warning") for line in lines)


def test_check_format_text_and_default_json(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\nint g(int a);\n")
    (tmp_path / "x.blood").write_text(
        "extern service L {\n    fn f(a: i32) -> i32\n    fn g(a: i64) -> i32\n    fn h()\n}\n"
    )
    r_json = subprocess.run(
        [sys.executable, "-m", "blood_bindgen", "check", "x.h", "x.blood"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert r_json.returncode == 1 and r_json.stdout.startswith("{")
    r_text = subprocess.run(
        [sys.executable, "-m", "blood_bindgen", "check", "x.h", "x.blood", "--format", "text"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert r_text.returncode == 1
    lines = r_text.stdout.splitlines()
    assert lines[0] == "x.blood:3: L.g: a: Blood has i64, C has int"
    assert lines[1].startswith("x.blood:4: L.h: unchecked (")
    assert lines[2] == "1 correct, 1 incorrect, 1 unchecked"


def test_action_keeps_json_when_args_passes_format_text(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n}\n")
    for args in ("--format text", "--format=text", "--", "--format text --"):
        code, lines = step(tmp_path, "x.blood", args)
        assert (code, lines) == (0, ["1 correct, 0 incorrect, 0 unchecked"]), (args, code, lines)


def test_binding_after_separator(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n}\n")
    (tmp_path / "-other.blood").write_text("// extra bindings\n")
    assert step(tmp_path, "x.blood", "-- -other.blood") == (0, ["1 correct, 0 incorrect, 0 unchecked"])


def test_fail_on_unchecked_before_separator(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn h()\n}\n")
    code, lines = step(tmp_path, "x.blood", "--", extra_env={"FAIL_ON_UNCHECKED": "true"})
    assert code == 1
    assert lines[0].startswith("::error file=x.blood,line=2::L.h: "), lines


def test_action_allows_expected_unchecked_via_args(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n}\n")
    code, lines = step(tmp_path, "x.blood", "--allow-unchecked 'L.h'", extra_env={"FAIL_ON_UNCHECKED": "true"})
    assert code == 0 and lines[-1] == "1 correct, 0 incorrect, 1 unchecked", lines
    assert not any(line.startswith("::error") for line in lines), lines
    assert lines[0].startswith("not checked (allowed): L.h (x.blood:3): "), lines
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n    fn extra()\n}\n")
    code, lines = step(tmp_path, "x.blood", "--allow-unchecked 'L.h'", extra_env={"FAIL_ON_UNCHECKED": "true"})
    assert code == 1 and lines[-1] == "1 correct, 0 incorrect, 2 unchecked", lines
    assert not any(line.startswith("::error") and "L.h:" in line for line in lines), lines
    assert lines[0].startswith("not checked (allowed): L.h (x.blood:3): "), lines
    assert lines[1].startswith("::error file=x.blood,line=4::L.extra: "), lines


def test_action_stdout_marks_allowed_unchecked(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n    fn extra()\n}\n")
    code, lines = step(tmp_path, "x.blood", "--allow-unchecked 'L.h'")
    assert code == 0 and lines[-1] == "1 correct, 0 incorrect, 2 unchecked", lines
    assert lines[0].startswith("not checked (allowed): L.h (x.blood:3): "), lines
    assert lines[1].startswith("not checked: L.extra (x.blood:4): "), lines


def test_action_step_summary_marks_allowed_unchecked(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n    fn extra()\n}\n")
    summary = tmp_path / "summary.md"
    code, _ = step(
        tmp_path,
        "x.blood",
        "--allow-unchecked 'L.h'",
        extra_env={"FAIL_ON_UNCHECKED": "true", "GITHUB_STEP_SUMMARY": str(summary)},
    )
    assert code == 1
    rows = [line for line in summary.read_text(encoding="utf-8").splitlines() if line.startswith("| `L.")]
    assert len(rows) == 2, rows
    assert rows[0].startswith("| `L.h` |") and rows[0].endswith(" (allowed) |"), rows
    assert rows[1].startswith("| `L.extra` |") and not rows[1].endswith(" (allowed) |"), rows
