# Using blood-bindgen from a coding agent

**Changing blood-bindgen itself?** Do this, in this order. It is what gets a pull request merged at the first try.

1. Comment on the issue that you take it, and open the pull request within an hour of the issue (a draft is fine).
2. Reproduce it first: `python tools/probe.py const TYPE "EXPR" VALUE` for a constant, `python tools/probe.py comment
   "LINE"` for a doc comment, `blood-bindgen generate FILE.h` for a header.
3. Write the test that fails, then the smallest fix. A value or type that cannot be computed for sure stays
   `unchecked` or left out: never guess.
4. Add one line to `CHANGELOG.md` under `## Unreleased`: what a user will notice.
5. Run `python tools/preflight.py` until it says `Ready`.
6. One issue per pull request, with `Closes #N`. Do not add dependencies, new imports or changes under `.github/`
   unless the issue asks: a person has to read those by hand.

[CONTRIBUTING.md](CONTRIBUTING.md) has the set up and where things are. The rest of this file is about using it. There
is also a [skill](skills/blood-bindgen/SKILL.md) to copy into your own project.

1. Run `blood-bindgen generate /usr/include/sqlite3.h --name sqlite --lib sqlite3 -o sqlite`. `--name` is the Blood
   package. `--lib` is the name for the linker, as in `-lsqlite3`.
2. Run `blood-bindgen verify sqlite`.
3. Read `sqlite/src/bindings.blood` for the exact signatures. Functions and constants keep their C names.
4. Call the library: put a test in `sqlite/src/sqlite_tests.blood` and run `blood test` in `sqlite`, or use the
   package from your own, as the programs in [examples](examples) do.

Each command prints one JSON object on stdout. If `ok` is false, read `details` and follow `fix`; `check` lists the
wrong declarations in `incorrect` instead.
Do not edit `bindings.blood` or `package.blood`: change the command and generate again. `generate` removes your edits.
If C needs memory of its own (`calloc`, `strdup`), declare it in your own package and list it in that package's `ffi`
symbols, as the programs in [examples](examples) do.

A wrong `--lib` fails only when Blood links, in `blood test` or `blood run`. `verify --link` finds it before, and says
which functions the installed library lacks: `--exclude` leaves them out. If `pkg-config` knows the library, pass
`--pkg-config NAME` for its flags.

If `verify` fails on a folder that an older blood-bindgen wrote, run `generate` again.

[README.md](README.md) explains how C types and pointers are translated, and how to use the bindings from another
package.

If a function is missing, look for its name in `report.json`:

| `why` | What to do |
|---|---|
| `variadic` | Add `--variadic 'FUNCTION=TYPE,...'` for each call that you need, with `i32`, `u32`, `i64`, `u64`, `f64`, `str` or `ptr`. The function is `FUNCTION_TYPE_...` |
| `inline`, `static inline`, `variadic function that needs a wrapper`, `va_list`, `function-like macro`, `array parameter`, `returns a function pointer`, `pointer to a function pointer`, `no prototype`, `calling convention` | Write a C function with a plain signature that calls it (below) |
| `packed or aligned struct`, `packed or aligned union`, `anonymous struct`, `bit-field NAME in a union`, `const bit-field NAME`, `unaligned member NAME`, `const unaligned member NAME`, `empty struct`, `empty union`, `over 256 KiB` | Write C functions that read and write the value |
| `by-value struct with bit-fields or packed members` | Write a C function that takes a pointer to it |
| `callback without a fixed prototype`, `type NAME`, `by-value field of unsupported type NAME`, `zero-length array`, `clang loses bytes of this union when it is passed by value`, `transparent union that C passes as its first member` | Write a C function that takes a pointer or plain values |
| `unavailable` | Nothing to bind: C refuses to call it |
| `hidden symbol` | Nothing to bind: the library does not export it |
| `Blood has its own function with this symbol`, `symbol that Blood cannot write`, `name that C cannot refer to` | Write a C function with another name that calls it |
| `symbol without the _ prefix` | macOS only: write a C function that calls it (below) |
| `global variable`, `not a constant`, `pointer`, `struct or union value`, `long double`, `unsupported number type`, `wide string`, `string that is not UTF-8` | Write a C function that returns it |
| `function alias` | Call the function that the macro names: it is usually bound already |
| `depends on where it is used` | It uses `__LINE__`, `__FILE__` or `__DATE__`: write the value in your code |
| `name that is not ASCII`, `name over 128 bytes` | Write the value in your code, under another name; for a struct, write C functions that read and write it |
| `type`, `void expression`, `initializer list`, `not a value` | Nothing to bind: there is no value |
| `implicit int` | A declaration has no type, which C no longer allows: fix the header, or write the C function yourself |
| `static variable`, `register variable`, `C cannot compile the wrapper` | With `--wrap`: write the C function yourself |
| `a macro replaces the name`, `the wrapper symbol is taken` | With `--wrap`: write a C function with another name |
| `the header defines NAME, which wrappers.c would define again` | Move the definition to a C file of the library, or write the C functions yourself |
| `the pointer would outlive the call`, `the name is taken` | With `--wrap`: there is no `set_NAME`; write it in C |

For `static inline`, function pointers and global variables, try `generate --wrap` first.

If a pointer is lent that C keeps, or an array became one value, add `--pointer FUNCTION.PARAM` or
`--array FUNCTION.PARAM` and generate again.

If the name is not there either, an included header declares it: add `--allow 'prefix*'`. Then only names that match
are bound, so give a pattern for every prefix that you need, constants too.

To write a C function, put it in a header of your own as `static inline`, and generate that header with `--wrap`. For
`deflateInit` of zlib, a function-like macro:

```c
// mine.h
#include <zlib.h>
static inline int mine_deflate_init(z_stream *stream, int level) { return deflateInit(stream, level); }
```

```sh
blood-bindgen generate mine.h --name zlib --lib z --wrap --allow 'mine_*' --allow 'deflate*' --allow 'Z_*' -o zlib
```

To check bindings that somebody wrote by hand, run `blood-bindgen check HEADER BINDINGS.blood`. An `unchecked` entry
is not a correct one.

## Details

### Pointers

C does not say what a pointer means. It stays C's, `Ptr<T>` or `MutPtr<T>`, if C may keep it: the function frees, is
a `set`, returns an object, takes a callback or a `T **`, or writes a struct with pointers (text: only if it frees, or
has a callback too). So does a struct that C returns, that starts a longer one (like `sockaddr`), lists functions,
holds pointers C writes, or is a `key`, and a pointer to an array such as `double (*)[2]`. The rest is lent for the
call: numbers as a slice, a struct as one (a slice if plural or counted), `T **` as one output (not if plural, or if a
count is next to it and `T` is no struct). A mutable `void *` needs a count next to it.

### Structs and names

A struct or union without a name is named after where it is: the type of `in` in `outer` is `outer_in`. The members
of an anonymous `struct { int d; };` join the parent if it is of the same kind and no field moves; otherwise they are in
`anon0`. C comments become `///` docs.

`T.zero()` sets every member to zero (in a union, the first one). For a `const` parameter,
`opt.map { move p => std.ffi.Ptr.as_const(p) }` turns an `Option<MutPtr>` into an `Option<Ptr>`. A string constant is
a `str`: pass `std.ffi.CStr.from_str(X)?`, with `std.mem.Arena` provided.

- `std.ffi.MutPtr.from_raw<T>(a.raw())` turns an `Address` back into a pointer: it needs `std.Unsafe`, and
  `ffi: Ffi {}` in your package. To store a callback, do the same with `f.raw()` and pass the result to `Address.of`.
- Bit-fields and unaligned members of packed structs are read with `T.name(s)` and written with
  `T.set_name(mut s, v)`; an array also takes an index. Structs with them cross only behind a pointer.
- On macOS, a function that `__asm__` gives a name without a leading `_` is left out.

### `check`

Functions are found by their symbol. A struct is paired with the C struct that the signatures put in its place, or else
by an equal or similar name: confirm a guess with `--struct Blood=C`. `not_stated` lists what was not compared. `check`
does not see `--wrap` symbols. It leaves `unchecked` a function that `fails`, and one with a type such as `gui.Rect`
that no file given declares. If two namespaces have a `Rect`, the report says `gui.Rect`, and so does `--struct`.
