# blood-bindgen

[![ci](https://github.com/DiegoCraft26/blood-bindgen/actions/workflows/ci.yml/badge.svg)](https://github.com/DiegoCraft26/blood-bindgen/actions/workflows/ci.yml)

Call C libraries from [Blood](https://github.com/anomalyco/blood) without writing the bindings by hand, and find the
mistakes in those that you did write.

From a C header:

```c
/* Smallest and largest value. */
typedef struct { double low, high; } range;
range stats_range(const double *values, size_t n);
```

`blood-bindgen generate stats.h --name stats --lib stats -o stats` writes a Blood package:

```blood
/// Smallest and largest value.
@repr(C) @derive(Copy)
pub struct range {
    pub low: f64
    pub high: f64
}

pub extern service C {
    fn stats_range(@ptr values: Option<[f64]>, n: std.ffi.CSize) -> range = "stats_range"
}
```

`blood-bindgen verify stats` then compares it with what clang does: struct layouts, how arguments are passed, and
constants.

`blood-bindgen check stats.h mine.blood` does it for bindings that you wrote. This one compiles, and gives wrong numbers:

```blood
@repr(C)
struct Range { low: f32, high: f32 }

extern service Stats {
    fn range(values: [f64]) -> Range = "stats_range"
}
```

```json
{
  "function": "Stats.range",
  "symbol": "stats_range",
  "file": "mine.blood",
  "line": 5,
  "differences": ["result: struct Range differs from range: size 8 align 4 in Blood, size 16 align 8 in C"]
}
```

In published bindings, `check` found and got fixed
[pointer mistakes in sudu](https://github.com/Bernardxu123/sudu/pull/2)
([#4](https://github.com/Bernardxu123/sudu/pull/4), [#5](https://github.com/Bernardxu123/sudu/issues/5)),
[a packed argument mismatch in bloodmagic](https://github.com/voidfab/bloodmagic/pull/4), and
[a missing length argument in sherpa-onnx-blood](https://github.com/sankity/sherpa-onnx-blood/pull/1).

It works on 62 libraries, among them SQLite, curl, OpenSSL, SDL and Vulkan: [15,384 functions](#tested).

## Before you choose

- It needs Linux (x86-64 or arm64) or macOS (arm64), Python 3.11 or newer, clang, and Blood 0.0.21 to 0.0.25.
  With another Blood version, `verify` still runs, and says so if it fails.
- C++, Intel Macs and Windows are not supported. Only `check` reads C++, for its `extern "C"` functions.
- The result is an ordinary Blood package. Its signatures follow C: you may need C memory, `calloc` and `std.Unsafe`.
- `verify` checks layouts and calls. It does not check who frees a pointer, or how long C keeps it.
- `generate` leaves out variadic functions without `--variadic`, `static inline` ones without `--wrap`, and more.
  `report.json` says why.

## Install

If you have Blood and clang: `pip install blood-bindgen`.

From nothing, on Ubuntu 24.04:

```sh
sudo apt-get install clang git curl python3-venv
curl -fsSLO https://raw.githubusercontent.com/anomalyco/blood/v0.0.25/tools/install/install.sh
sh install.sh --version 0.0.25
python3 -m venv ~/.venvs/blood-bindgen
~/.venvs/blood-bindgen/bin/pip install blood-bindgen
export PATH="$HOME/.venvs/blood-bindgen/bin:$HOME/.blood/bin:$PATH"
```

## First run

Install the development package of the library too (here `libzstd-dev`):

```console
$ blood-bindgen generate /usr/include/zstd.h --name zstd --lib zstd -o zstd
{"ok": true, "functions": 66, "structs": 3, "opaque": 4, "constants": 74, "skipped": {"macro": 8}}

$ blood-bindgen verify zstd
{"ok": true, "structs_checked": 3, "functions_checked": 66}
```

The result is an ordinary Blood package. This calls the real library:

```blood
// zstd/src/zstd_tests.blood, then run `blood test` in zstd
namespace zstd

test "compress" {
    provide { C } {
        let text: [u8] = "blood blood blood blood blood blood blood blood"
        let size = std.ffi.CSize.from_u64(text.len())
        let packed: Vec<u8> = Vec.filled(C.ZSTD_compressBound(size).to_u64(), 0u8)
        let room = std.ffi.CSize.from_u64(packed.len())
        let written = C.ZSTD_compress(mut packed, room, .Some(text), size, ZSTD_CLEVEL_DEFAULT)
        assert C.ZSTD_isError(written) == 0 && written.to_u64() < text.len()
    }
}
```

The counts depend on the version of the library. The programs in [examples](examples) do more.

## Commands

```
blood-bindgen generate HEADER --name NAME [-o DIR | --dry-run] [--lib LIB] [--allow GLOB]
                       [--exclude GLOB] [--include HEADER] [-I DIR] [-D MACRO] [--wrap]
                       [--pointer FUNCTION.PARAM] [--array FUNCTION.PARAM]
                       [--variadic FUNCTION=TYPE,...] [--pkg-config NAME] [--std STD]
blood-bindgen verify DIR [--link] [-L DIR]
blood-bindgen check HEADER BINDINGS... [--include HEADER] [-I DIR] [-D MACRO] [--struct BLOOD=C] [--only GLOB]
                    [--exclude GLOB] [--fail-on-unchecked] [--allow-unchecked GLOB] [--pkg-config NAME]
                    [--std STD] [--format json|text|markdown] [--quiet]
```

- With `--fail-on-unchecked`, `check` exits with status 1 if it cannot verify a declaration. By default it lists
  these declarations in `unchecked` and fails only for incorrect declarations or errors. Pass `--allow-unchecked GLOB`
  (repeatable) to accept known unchecked names while still failing on new unchecked entries and any `incorrect` entry.
- `--only GLOB` (repeatable) makes `check` report only declarations whose names match, and `--exclude GLOB`
  (repeatable) skips matching declarations, overriding `--only`. Filtering happens before `--allow-unchecked` and
  `--fail-on-unchecked` are evaluated, so a filtered-out incorrect declaration does not fail the check.
- `--std c23` reads the header as that standard of its language.
- `check --format text` prints one line per problem instead of JSON (add `-q` / `--quiet` to omit non-error lines
  and the trailing summary line); `--format markdown` renders Markdown summary and problem tables for PR comments or
  CI reports.
- `--lib` is the linker name, as in `-lz`. Only `verify --link` checks it: it links a small C program, and says which
  functions the installed library lacks. `-L` is the folder of the library, if the linker does not find it.
- `--pkg-config gobject-2.0` adds the `-I`, `-D` and `--lib` that `pkg-config` gives, and `verify --link` uses its `-L`.
  For a library from Homebrew, add `-I /opt/homebrew/include`, and put
  `macos: Link { ld_flags: ["-L/opt/homebrew/lib"] }` in the `ffi` of your own package.
- `generate` binds what `HEADER` itself declares. For declarations in included headers, use `--allow`: SDL2 needs
  `--allow 'SDL_*'`. It then picks everything by name, constants too: Lua needs `--allow 'lua*' --allow 'LUA*'`.
- `--variadic 'printf=str,f64'` binds a variadic function for these arguments after the fixed ones, as
  `printf_str_f64`. Repeat it for other calls. The types are `i32`, `u32`, `i64`, `u64`, `f64`, `str` and `ptr`.
- If the header needs another one before it, add `--include stdio.h`.
- Run `verify` from the same folder as `generate`.
- `--wrap` also binds `static inline` functions, functions that return a function pointer or take a pointer to one, and
  global variables. `counter` is read with `C.counter()` and, unless it is `const`, written with `C.set_counter(x)`. An
  array gives a pointer to its first element, also if it is an array of arrays. Generate on the system that builds the package. Blood can pass a function
  pointer back to C, but cannot call it.

`DIR` gets `package.blood`, `src/bindings.blood`, `report.json` and, with `--wrap`, `native/wrappers.c`. `generate`
replaces the files that it wrote before, with your changes to them. It does not replace a package that it did not write.

`generate` and `check` run nothing from the header (clang only compiles it). `verify` builds and runs the package in
`DIR` with C from the header: run it only on a header and a folder that you trust.

Commands print one JSON object on stdout, and messages for people on stderr. The exit code is 0 for success, 1 if the
bindings are wrong, and 2 for a usage error or an invalid header. Errors have `error`, `details` and `fix`.

## What verify checks

A wrong binding often compiles, and then corrupts memory. `verify` compares the bindings with C, without the compiled
library: it fills every struct field in C and reads it back in Blood, compares how Blood and clang pass the arguments
and result of every function, and compares every constant, floats bit by bit.

## Calling C

Functions and constants keep their C names. A function-like macro is left out.

C may keep the address of a struct or a buffer, as zlib does with `z_stream`. Make those in C memory, with `calloc`,
`malloc` or `strdup`, declared in your own package and listed in its `ffi` symbols, as the
[zlib](examples/zlib/main.blood) and [libuv](examples/libuv/main.blood) examples do. Do not add them to the generated
`package.blood`: `verify` then fails, and the next `generate` removes them.

`.None` is NULL. To have C fill a struct, pass a variable: `let s = Option.Some(T.zero())`, then `f(mut s)`.

## Check bindings written by hand

`check` compares the `extern service` declarations and `@repr(C)` structs of any Blood files with a C header. Pass
every file that declares a type the services use, as [below](#your-own-types), or a folder with all of them.
Constants with the name of a macro or an enumerator are compared by value. In place of a header, `check` also takes a C,
C++ (`.cpp`) or Objective-C (`.mm`) file, for the `extern "C"` functions of a shim: pass the `-I` that its includes
need. The JSON has three lists: `correct`, `incorrect` and `unchecked`, with reasons, files and lines. The exit code is
1 only if something is incorrect: read `unchecked` too. A correct entry says that the types agree, not who frees a
pointer or how long a buffer lives. [AGENTS.md](AGENTS.md#details) says how `check` pairs functions and structs.

### In a pull request

In GitHub Actions, this checks the bindings on each push, and marks what is wrong on its line:

```yaml
- uses: actions/checkout@v7
- uses: DiegoCraft26/blood-bindgen@v0.5.0
  with:
    header: native/shim.h  # or the .c or .cpp file
    bindings: src
    args: -I native
    warn-on-unchecked: "true"  # optional: emit ::warning annotations
```

It needs no Blood: only clang, which the Ubuntu and macOS machines of GitHub have.

## Your own types

C says `void *` or `char *` where you know more. Declare the function again with your type, list its symbol in `ffi`,
and run `check`. A Blood function needs a symbol (`@c_fn`) before C can call it. In a workspace, run
`blood run app.main`:

```blood
// workspace.blood
Workspace { members: ["app", "sqlite"] }
// app/package.blood
Package {
    name: "app"
    entry: "app.main"
    ffi: Ffi { symbols: ["sqlite3_exec", "app_on_row"] }
    deps: [Dep { name: "sqlite", source: .Path { path: "../sqlite" }, allow_ffi: true }]
}
// app/main.blood
namespace app
@repr(C) @derive(Copy)
struct Rows { count: i32 }
extern service Sql {
    fn exec(
        db: Option<std.ffi.MutPtr<sqlite.sqlite3>>, sql: std.ffi.CStr,
        row: std.ffi.CFn<fn(mut Rows, i32, std.ffi.Ptr<std.ffi.Ptr<u8>>, std.ffi.Ptr<std.ffi.Ptr<u8>>) -> i32>,
        mut rows: Rows, error: Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>,
    ) -> i32 = "sqlite3_exec"
    @c_symbol("app_on_row")
    fn on_row() -> std.ffi.CFn<fn(mut Rows, i32, std.ffi.Ptr<std.ffi.Ptr<u8>>, std.ffi.Ptr<std.ffi.Ptr<u8>>) -> i32>
}
@c_fn("app_on_row")
fn on_row(
    mut rows: Rows, columns: i32, values: std.ffi.Ptr<std.ffi.Ptr<u8>>, names: std.ffi.Ptr<std.ffi.Ptr<u8>>,
) -> i32 {
    rows.count += 1
    0
}
pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {
    provide { sqlite.C, Sql } {
        let db: Option<std.ffi.MutPtr<sqlite.sqlite3>> = .None
        assert sqlite.C.sqlite3_open(.Some(c":memory:"), mut db) == sqlite.SQLITE_OK
        let rows = Rows { count: 0 }
        assert Sql.exec(db, c"select 4 union all select 5", Sql.on_row(), mut rows, .None) == sqlite.SQLITE_OK
        std.sys.Stdio.write_out("${rows.count} rows\n")?
        assert sqlite.C.sqlite3_close(db) == sqlite.SQLITE_OK
    }
}
```

```console
$ blood-bindgen check /usr/include/sqlite3.h app/main.blood sqlite/src/bindings.blood
```

## Types

| C | Blood |
|---|---|
| `int`, `unsigned char`, `double` | `i32`, `u8`, `f64` |
| `long`, `size_t` | `std.ffi.CLong`, `std.ffi.CSize` (`from_i64`, `to_u64`, ...) |
| `long`, `size_t` in a struct | `i64`, `u64` |
| Pointer in a struct | `Address` |
| `const char *` | `Option<std.ffi.CStr>`, as in `.Some(c"text")` |
| `const T *`, `const void *` | `@ptr x: Option<[T]>`, `@ptr x: Option<[u8]>` |
| `T *` to numbers | `@ptr mut x: [T]` |
| `const struct S *`, `struct S *`, `struct S` | `x: Option<S>`, `mut x: Option<S>`, `move x: S` |
| Output `T **` | `mut x: Option<std.ffi.MutPtr<T>>` |
| Function pointer | `Option<std.ffi.CFn<fn(...) -> R>>` |
| Any other pointer | `Option<std.ffi.MutPtr<T>>`, or `Ptr<T>` if it is `const` |

A union is a `@repr(C, union)` struct: build it with one field, as in `number { f: 1.5 }`. Blood asks for
`std.Unsafe` to read a `bool`, a struct or a union out of it.

## Pointers

C does not say what a pointer means, so `generate` guesses. A pointer that C may keep stays C's, `Ptr<T>` or
`MutPtr<T>`. The rest is lent to C for the call, as a slice or a struct.
The rules are in [AGENTS.md](AGENTS.md#details).

If a guess is wrong, `--pointer FUNCTION.PARAM` passes C's pointer and `--array FUNCTION.PARAM` lends a slice (not of
pointers). Both take globs, can be repeated, are repeated by `verify`, and fail if they match nothing. `--pointer` wins:

```console
$ blood-bindgen generate /usr/include/zlib.h --name zlib --lib z -o zlib \
    --pointer 'compress*.source' --array 'crc32.buf'
```

## Limits

- Some headers do not show what C does: `LZ4_loadDict` and `ZSTD_CCtx_refPrefix` keep the buffer for a later call,
  `png_read_image` takes many rows through a `T **`, and `strcpy` returns a pointer into your buffer. Use `--pointer`.
- Blood frees a buffer or a string after its last use. If C keeps its address, as `sqlite3_bind_text` with
  `SQLITE_STATIC` does, use C memory or `defer` a use of it.
- A slice that C writes cannot be NULL, and C does not know its length: pass at least what the function writes. A C
  array type, such as `uuid_t`, is a slice too, and its length is not checked.
- Inline functions, packed unions and bit-fields directly in a union are left out. A struct or union that
  cannot be translated still works behind a pointer.
- Plain `char` is `u8` on Linux arm64 and `i8` elsewhere, and `uint64_t` is `CULong` on Linux and `u64` on macOS, as in
  C. Generate the bindings again on each platform.
- [AGENTS.md](AGENTS.md#details) covers bit-fields, packed structs and addresses kept in structs.

## Tested

`verify` passes for the 15,384 functions and 1,674 structs that blood-bindgen binds in the 62 libraries of
[tests/libraries.txt](tests/libraries.txt), on Ubuntu 24.04 x86-64 with clang 18.1.3, Blood 0.0.25 and the headers of
SDL 3.2.0. The CI installs all of them but SDL3.

A library that does not work is the best bug report.
[Open an issue](https://github.com/DiegoCraft26/blood-bindgen/issues), or [add it to the tests](CONTRIBUTING.md).

Want to help? Start with a [good first issue](https://github.com/DiegoCraft26/blood-bindgen/labels/good%20first%20issue).

Thanks to those who already did: @dmulizhihui, [@FuzzyLogic112](https://github.com/FuzzyLogic112),
[@ZZ-ux16](https://github.com/ZZ-ux16), [@gravion-ux](https://github.com/gravion-ux),
[@Anshieee](https://github.com/Anshieee), [@shi1720](https://github.com/shi1720),
[@shumaimai](https://github.com/shumaimai) and [@AnkitPandit120](https://github.com/AnkitPandit120).

## License

[MIT](LICENSE)
