"""Calls a small C library, because a wrong idea of what a pointer means passes every other check."""

import subprocess

from test_cli import cli, needs_blood

HEADER = """
typedef struct { long a, b; } pair;
typedef struct { int size; } file;
typedef struct { int id; } node;
long sum(const pair *p);
int grow(pair *p, long by);
long total(const pair *items, int count);
void each(int count, void (*callback)(pair p, void *context), void *context);
file *file_open(int size);
int file_size(const file *f);
int file_live(void);
void file_close(file *f);
int fill(void *out, unsigned long size);
int find(int wanted, node **out);
"""

SOURCE = """
#include <stdlib.h>
#include "calls.h"
static int live;
static node found = {5};
long sum(const pair *p) { return p ? p->a + p->b : -1; }
int grow(pair *p, long by) { if (!p) return 0; p->a += by; return 1; }
long total(const pair *items, int count) { long t = 0; while (count--) t += sum(items++); return t; }
void each(int count, void (*callback)(pair p, void *context), void *context) {
    for (int i = 0; i < count; i++) callback((pair){i, 10}, context);
}
file *file_open(int size) { file *f = malloc(sizeof *f); f->size = size; live++; return f; }
int file_size(const file *f) { return f->size; }
int file_live(void) { return live; }
void file_close(file *f) { live--; free(f); }
int fill(void *out, unsigned long size) { for (unsigned long i = 0; i < size; i++) ((char *)out)[i] = 7; return 1; }
int find(int wanted, node **out) { *out = wanted ? &found : 0; return wanted; }
"""

TESTS = """namespace calls

test "a struct can be lent, changed or NULL" {
    provide { C } {
        assert C.sum(.Some(pair { a: 1, b: 2 })).to_i64() == 3 && C.sum(.None).to_i64() == -1
        let p: Option<pair> = .Some(pair { a: 1, b: 2 })
        assert C.grow(mut p, std.ffi.CLong.from_i64(4)) == 1
        assert (p ?? pair { a: 0, b: 0 }).a == 5
        let none: Option<pair> = .None
        assert C.grow(mut none, std.ffi.CLong.from_i64(4)) == 0 && none.is_none()
    }
}

test "arrays and buffers" {
    provide { C } {
        let items: [pair; 2] = [pair { a: 1, b: 2 }, pair { a: 3, b: 4 }]
        assert C.total(.Some(items), 2).to_i64() == 10
        let buffer: Vec<u8> = Vec.filled(3, 0u8)
        assert C.fill(mut buffer, std.ffi.CULong.from_u64(3)) == 1 && buffer[2] == 7
    }
}

test "C gets its own pointer back" {
    provide { C } {
        let f = C.file_open(9)
        assert C.file_size(f.map({ move p => std.ffi.Ptr.as_const(p) })) == 9 && C.file_live() == 1
        C.file_close(f)
        assert C.file_live() == 0
    }
}

@c_fn("calls_check_pair")
fn check_pair(move p: pair, context: Option<std.ffi.MutPtr<()>>) {
    assert p.b == 10 && context.is_none()
}

extern service Callbacks {
    @c_symbol("calls_check_pair") fn check_pair() -> std.ffi.CFn<fn(move pair, Option<std.ffi.MutPtr<()>>)>
}

test "C calls back with a struct by value and a NULL context" {
    provide { C, Callbacks } { C.each(3, .Some(Callbacks.check_pair()), .None) }
}

test "an output pointer can stay NULL" {
    provide { C } {
        let out: Option<std.ffi.MutPtr<node>> = .None
        assert C.find(0, mut out) == 0 && out.is_none()
        assert C.find(1, mut out) == 1 && out.is_some()
    }
}
"""


@needs_blood
def test_calls(tmp_path):
    (tmp_path / "calls.h").write_text(HEADER)
    code, out, _ = cli("generate", "calls.h", "--name", "calls", "-o", "out", cwd=tmp_path)
    assert (code, out["skipped"]) == (0, {}), out
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    package = tmp_path / "out"
    (package / "calls.h").write_text(HEADER)
    (package / "calls.c").write_text(SOURCE)
    manifest = package / "package.blood"
    manifest.write_text(
        manifest.read_text().replace("libs: []", 'c_sources: ["calls.c"]').replace("symbols: [", 'symbols: ["calls_*",')
    )
    (package / "src/calls_tests.blood").write_text(TESTS)
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=package, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
