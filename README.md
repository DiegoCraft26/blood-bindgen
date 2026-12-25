# blood-bindgen

Generate [Blood](https://github.com/anomalyco/blood) bindings from a C header, and verify them against C.

```console
$ blood-bindgen generate /usr/include/zstd.h --name zstd --lib zstd -o zstd
{"ok": true, "functions": 71, "structs": 4, "opaque": 4, "constants": 83, "skipped": {"macro": 10}}

$ blood-bindgen verify zstd
{"ok": true, "structs_checked": 4, "functions_checked": 71}
```

The result is an ordinary Blood package. This calls the real library:

```blood
provide { C } {
    let text: [u8] = "blood blood blood blood blood blood blood blood"
    let size = std.ffi.CSize.from_u64(text.len())
    let limit = C.ZSTD_compressBound(size)

    let packed: Vec<u8> = Vec.filled(limit.to_u64(), 0u8)
    let packed_size = C.ZSTD_compress(mut packed, limit, .Some(text), size, ZSTD_CLEVEL_DEFAULT)
}
```

## Install

You need Linux x86-64, Python 3.11 or newer, clang, and Blood 0.0.23.

```sh
pip install git+https://github.com/DiegoCraft26/blood-bindgen
```

## Why verify

A wrong binding often compiles, and then corrupts memory or reads an argument from the wrong register.
`blood check` cannot see that. It also ignores the signature of an external function that nobody calls.

`verify` compares the bindings with C:

- **Structs.** C fills every field with a distinct value, and Blood reads it back. A wrong type, order, size or sign
  fails.
- **Functions.** Blood and clang both compile a declaration of every function, and `verify` compares how they pass
  each argument and result.

It takes a second or two and does not need the compiled library. C also computes the values of all constants.

## Use

```
blood-bindgen generate HEADER --name NAME -o DIR [--lib LIB] [--allow GLOB]
                       [--include HEADER] [-I DIR] [-D MACRO]
blood-bindgen verify DIR
```

- `generate` binds what `HEADER` itself declares. If the declarations are in headers that it includes, add
  `--allow 'prefix*'`. For example, SDL3 needs `--allow 'SDL_*'`.
- If the header needs another one before it, add `--include stdio.h`.
- Run `verify` from the same folder as `generate`.

`DIR` gets three files:

| File | Content |
|---|---|
| `package.blood` | The package, its symbols and the libraries to link |
| `src/bindings.blood` | Structs, constants and the `C` service |
| `report.json` | What was left out, and why |

Both commands print one JSON object on stdout, and messages for people on stderr. The exit code is 0 for success, 1 if
the bindings are wrong, and 2 for a usage error or an invalid header. Errors have `error`, `details` and `fix`.

### From another package

Put both packages in a workspace:

```blood
// workspace.blood
Workspace { members: ["app", "sqlite"] }

// app/package.blood
Package {
    name: "app"
    entry: "app.main"
    deps: [Dep { name: "sqlite", source: .Path { path: "../sqlite" }, allow_ffi: true }]
}
```

Names have the prefix of the package: `provide { sqlite.C } { sqlite.C.sqlite3_threadsafe() }`, `sqlite.SQLITE_OK`.

### Callbacks

A Blood function needs a symbol before C can call it. This one is for `sqlite3_exec`:

```blood
@c_fn("app_on_row")
fn on_row(
    context: Option<std.ffi.MutPtr<()>>, columns: i32,
    values: Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>, names: Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>,
) -> i32 { 0 }

extern service Callbacks {
    @c_symbol("app_on_row")
    fn on_row() -> std.ffi.CFn<fn(Option<std.ffi.MutPtr<()>>, i32, Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>, Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>) -> i32>
}
```

Add `ffi: Ffi { symbols: ["app_on_row"] }` to `app/package.blood`, provide `Callbacks` together with `sqlite.C`, and
pass `.Some(Callbacks.on_row())`. The type to write is in `bindings.blood`.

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
| `T **` | `mut x: Option<std.ffi.MutPtr<T>>` |
| Function pointer | `Option<std.ffi.CFn<fn(...) -> R>>` |
| Any other pointer | `Option<std.ffi.MutPtr<T>>`, or `Ptr<T>` if it is `const` |

A C declaration does not say what a pointer means, so three rules decide:

- **Arrays.** `S *` or `void *` next to an integer named like a size, as in `void *dst, size_t capacity`, is a slice.
- **Structs that belong to C.** If a function returns `S *` or writes to `S **`, every `S *` stays a pointer. Blood
  never passes a copy to a function that expects the original.
- **Output pointers.** Any other `T **` is one pointer that C writes.

`std.ffi.Ptr.as_const` turns a `MutPtr` into the `Ptr` of a `const` parameter.

## Limits

- `verify` proves that both sides agree on layouts and calls. It cannot know who frees a pointer, how long a buffer
  lives, or if one of the rules above guessed wrong. Read the documentation of the C library.
- `Address` can hold a pointer that came from C. To store the address of Blood memory, you need `std.Unsafe`.
- A slice that C writes cannot be NULL, and C does not know its length: pass at least what the function writes, which
  is one element for an output such as `int *count`.
- Unions, bit-fields, packed structs, and variadic and inline functions are left out. `report.json` lists them. A
  struct that cannot be translated still works behind a pointer.
- C++, macOS and Windows are not supported yet.
- Blood changes often. Each release of blood-bindgen supports one version of Blood.

## Tested

`verify` passes for the 9,620 functions and 906 structs that blood-bindgen binds in these 26 libraries, on CachyOS
with clang 23. CI checks all of them except SDL3 on Ubuntu 24.04 with clang 18:

ALSA, bzip2, cairo, curl, Expat, GLFW, libgit2, libjpeg, libpng, libsodium, libuv, LZ4, ncurses, OpenSSL (EVP), Opus,
PCRE2, PortAudio, Readline, SDL2, SDL3, SQLite, Vulkan, X11, xz, zlib, Zstandard.

The [examples](examples) call SQLite, zlib and Zstandard from Blood.

A library that does not work is the best bug report.
[Open an issue](https://github.com/DiegoCraft26/blood-bindgen/issues), or [add it to the tests](CONTRIBUTING.md).

## License

[MIT](LICENSE)
