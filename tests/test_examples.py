"""Builds every program in examples/ against its library and runs it."""

import functools
import http.server
import pathlib
import shlex
import shutil
import subprocess
import threading

import pytest
from system import find, homebrew, native
from test_cli import cli, needs_blood

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"
# header under /usr/include that must be installed -> what the program prints
FACE = """\
..........####..........
.....##############.....
...##################...
..####################..
.#####....####....#####.
.######################.
.######################.
.######..........######.
..####################..
...##################...
.....##############.....
..........####..........
"""
SIGNED = """\
6dd61c1551af377e7eed840ba87d40da8c947a0f927885202edddc2bae98a166
64 bytes: 1ff6c0b9d65046b7...
attack at dawn: signed
attack at dusk: not signed
"""
TRIANGLE = """\
################################
##..##..##..##..##..##..##..##..
####....####....####....####....
##......##......##......##......
########........########........
##..##..........##..##..........
####............####............
##..............##..............
################................
##..##..##..##..................
####....####....................
##......##......................
########........................
##..##..........................
####............................
##..............................
"""
OUTLINE = """\
library
  book year=1955: Pedro Páramo
  book year=1963: Rayuela
line 2: mismatched tag
"""
EXPECTED = {
    "bz2": ("bzlib.h", "roundtrip: bzip2 roundtrip works\n"),
    "cairo": ("cairo/cairo.h", FACE),
    "cjson": ("cjson/cJSON.h", '{"name":"blood","version":1,"scores":[10,20]}\n'),
    "curl": ("curl/curl.h", "hello from the server\n"),
    "expat": ("expat.h", OUTLINE),
    "jansson": ("jansson.h", 'Pedro Páramo, 1955\nRayuela, 1963\n{"title":"2666","year":2004}\n'),
    "libuv": ("uv.h", "the timer fired 3 times\n"),
    "lua": ("lua5.4/lua.h", "area(6, 7) = 42\nerror: [string \"error('no more paper')\"]:1: no more paper\n"),
    "png": ("png.h", TRIANGLE),
    "sodium": ("sodium.h", SIGNED),
    "sqlite": ("sqlite3.h", "Rayuela, 1963\nPedro Páramo, 1955\n3 rows, 24 bytes of titles\n"),
    "zlib": ("zlib.h", "18890 -> 4495 -> 18890 bytes\nbad input: -3\n"),
}


def test_every_example_has_its_output():
    assert set(EXPECTED) == {p.name for p in EXAMPLES.iterdir()}


@pytest.fixture
def url(tmp_path):
    (tmp_path / "hello.txt").write_text("hello from the server\n")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=tmp_path)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}/hello.txt"
        server.shutdown()


@needs_blood
@pytest.mark.parametrize("name", [p.name for p in sorted(EXAMPLES.iterdir())])
def test_example(name, url, tmp_path):
    header, expected = EXPECTED[name]
    if not find(header):
        pytest.skip(f"{header} is not installed")
    shutil.copytree(EXAMPLES / name, tmp_path / "app")
    program = tmp_path / "app/main.blood"
    program.write_text(native(program.read_text()))
    (tmp_path / "workspace.blood").write_text(f'Workspace {{ members: ["app", "{name}"] }}\n')
    # The command is the one in the comment at the top of the program.
    command = (EXAMPLES / name / "main.blood").read_text().split("`blood-bindgen ")[1].split("`")[0]
    command = command.replace("/usr/include/", str(find(header))[: -len(header)])
    brew = ["-I", "/opt/homebrew/include"] if str(find(header)).startswith("/opt/homebrew") else []
    code, out, _ = cli(*shlex.split(command), *brew, cwd=tmp_path)
    assert code == 0, out
    homebrew(tmp_path / name / "package.blood", find(header))
    args = ["--", url] if name == "curl" else []
    r = subprocess.run(
        ["blood", "run", "app.main", "--db", tmp_path / ".store", *args], cwd=tmp_path, capture_output=True, text=True
    )
    if name == "bz2":
        first, _, rest = r.stdout.partition("\n")
        assert r.returncode == 0 and first.startswith("compressed bytes: "), r.stdout + r.stderr
        assert rest == expected, r.stdout + r.stderr
    else:
        assert (r.returncode, r.stdout) == (0, expected), r.stdout + r.stderr
