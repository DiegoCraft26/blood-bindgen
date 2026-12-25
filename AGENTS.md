# Using blood-bindgen from a coding agent

1. Run `blood-bindgen generate /usr/include/sqlite3.h --name sqlite --lib sqlite3 -o sqlite`. `--name` is the Blood
   package. `--lib` is the name for the linker, as in `-lsqlite3`.
2. Run `blood-bindgen verify sqlite`.
3. Read `sqlite/src/bindings.blood` for the exact signatures. Functions and constants keep their C names.
4. Write a test that calls the library in `sqlite/src/sqlite_tests.blood`, and run `blood test` in
   `sqlite`. See [examples](examples).

Each command prints one JSON object on stdout. If `ok` is false, read `details` and follow `fix`.
Do not edit `bindings.blood`: change the command and generate again.

[README.md](README.md) explains how C types and pointers are translated, and how to use the bindings from another
package.

If a function is missing, look for its name in `report.json`:

| `why` | What to do |
|---|---|
| `variadic`, `inline`, `static inline`, `va_list`, `function-like macro`, `array parameter`, `array of pointers`, `returns a function pointer`, `pointer to a function pointer`, `no prototype` | Write a C function with a plain signature that calls it, and bind that |
| `union`, `bit-field`, `packed or aligned struct`, `anonymous struct` | Write C functions that read and write the value |
| `global variable`, `not an integer or string constant` | Write a C function that returns it |

If the name is not there either, an included header declares it: add `--allow 'prefix*'`.

To change blood-bindgen itself, read [CONTRIBUTING.md](CONTRIBUTING.md).
