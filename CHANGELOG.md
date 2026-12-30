# Changelog

## Unreleased

- `check` evaluates `.is_finite()`, `.is_infinite()`, and `.is_nan()` on floating-point constants (by @j-w-i).
- `check` evaluates `.exp()`, `.exp2()`, `.ln()`, `.log2()`, and `.log10()` on floating-point constants (by @j-w-i).
- `check` evaluates `.cbrt()` and `.hypot()` on floating-point constants (by @j-w-i).
- `check` evaluates `.to_bits()` on typed `f32`/`f64` constants (by @j-w-i).
- `check` now leaves hexadecimal `from_bits` constants with mismatched suffixes or misplaced underscores unchecked,
  and accepts uppercase hex digits and prefixes (by @mmelika).
- The GitHub Action stdout log now labels unchecked entries matched by `--allow-unchecked` as `not checked (allowed)`
  (by @j-w-i).
- `check` evaluates typed integer `.saturating_mul()` and `.wrapping_neg()` calls in constant expressions (by @j-w-i).
- `check` evaluates `.min()` and `.max()` on floating-point constants (by @j-w-i).
- `check` adds `--format markdown` to render Markdown summary, incorrect, and unchecked tables for PR comments and CI
  reports (by @j-w-i).
- `check` evaluates `.round()`, `.trunc()`, and `.sqrt()` on floating-point constants (by @j-w-i).
- `check` adds `-q` / `--quiet` to omit non-error lines and the trailing summary in `--format text` mode (by @j-w-i).
- `check` evaluates `.popcount()` on unsigned typed integer constants while preserving the receiver type (by @j-w-i).
- `check` evaluates multi-line `const` expressions, C `static const` scalar constants, byte-string array constants
  (`b"..."`), and `.to_<int>()` / `.to_<float>()` constant conversions.
- `check` evaluates top-level constant `if <cond> { <then> } else { <else> }` expressions (including `else if` chains
  and nested `if/else`) (by @j-w-i).
- `check` adds repeatable `--only GLOB` and `--exclude GLOB` filters (exclude overrides only) so a run can be
  scoped to matching declarations, with a stderr warning for patterns that match nothing (by @shubham17290).
- `check` evaluates `.abs()`, `.floor()`, and `.ceil()` on floating-point constants (by @gravion-ux).
- `check` evaluates `.swap_bytes()`, `.reverse_bits()`, `.rotate_left()` and `.rotate_right()` on typed integer
  constants (by @mmelika).
- `check` compares `std.f32.from_bits` and `std.f64.from_bits` constants with decimal bit patterns, including digit
  separators (by @SatyaA27).
- `check` evaluates `.leading_zeros()` and `.trailing_zeros()` on typed integer constant expressions (by @j-w-i).
- `check` evaluates typed floating-point comparison constant expressions like `1.0f64 < 2.0f64` and `1.0f32 == 1.0f32`
  (leaving untyped or mismatched-suffix comparisons unchecked) (by @j-w-i).
- `check` evaluates typed integer `.wrapping_add()`, `.wrapping_sub()`, `.wrapping_mul()`, `.saturating_add()`,
  `.saturating_sub()`, and `.abs()` calls in constant expressions (by @j-w-i).
- `check` evaluates `%` in floating-point constants, keeping the sign of the dividend (by @mmelika).
- `generate` drops Doxygen `@license` and `@name` metadata lines while keeping them in code examples (by @Fzufixer).
- `generate` drops Doxygen `@include`, `@snippet`, and `@test` metadata lines (by @drex11137-bot).
- `generate` leaves Doxygen `@image` lines and `@dot` diagrams out of docs, except in code examples (by @mmelika).
- `check` evaluates `==` and `!=` between boolean constants. An unsupported operand of `&&` or `||` now leaves the
  expression unchecked even when the other operand determines the result (by @mmelika).
- `check` allows underscores in decimal float exponents like `1e+1_0` (by @wakashegepromax).
- `generate` leaves out Doxygen `@internal` ... `@endinternal` notes (by @chiragdhunna).
- `check` resolves `const` declarations that reference earlier scalar constants in declaration order (by
  @nikhiljangid120).
- `generate` drops Doxygen `@copydoc`, `@cite`, and `@example` metadata lines (by @shubhansh13).
- `check` evaluates integer comparison constant expressions like `1i32 == 1i32` and `2i32 > 1i32` (by
  @nikhiljangid120).
- `generate` drops Doxygen `@anchor` and `@headerfile` metadata lines (by @Song-d-s).
- `generate` drops Doxygen `@relates`, `@memberof`, and `@overload` metadata lines (by @gravion-ux).
- `check` evaluates floating-point arithmetic constant expressions like `1.0 / 2.0` and `2.0 * 3.0` (by
  @nikhiljangid120).
- `generate` translates Doxygen `@section`, `@subsection`, and `@subsubsection` to Markdown headings (by @zgndia).
- `generate` translates Doxygen `@i`/`\i` to italics and leaves italic commands inside code spans unchanged (by @mzbgq29-ui).
- The GitHub Action marks allowed unchecked entries in `GITHUB_STEP_SUMMARY` (by @nikhiljangid120).
- `check` ignores trailing semicolons on `const` declarations (by @a83554350-ship-it).
- `check` evaluates parenthesized floating-point constants like `(1.5)` and `-(1.5)` (by @Alexander683).
- `check --format text` marks entries allowed by `--allow-unchecked` as `unchecked, allowed` (by @nikhiljangid120).
- `check` reports clearer slice/`@ptr` mismatch diagnostics and keeps later parameters aligned (by @Alexander683).
- `check` evaluates boolean constant expressions like `!false`, `true && false`, and `false || true` (by
  @nikhiljangid120).
- `check` adds `--allow-unchecked GLOB` (repeatable) so `--fail-on-unchecked` can ignore expected unchecked entries
  without emitting Action error annotations for them (by @j-w-i).
- `check` accepts deliberately oversized `@repr(C)` opaque integer-array buffers passed to C behind a single-object
  pointer (by @j-w-i).
- `check` parses hexadecimal, octal, and binary fixed array lengths like `[u8; 0x10]` (by @Alexander683).
- `check` compares an `-> Option<str>` result with C's `char *`, and says why a bare `str` cannot cross the C ABI (by
  @Alexander683).
- The GitHub Action keeps its JSON format and failure options when `args` contains `--` (by @binaryguru101).
- The GitHub Action no longer fails a passing check when `args` has `--format text` (by @Alexander683).
- The Action reports errors when both `fail-on-unchecked` and `warn-on-unchecked` are enabled (by @binaryguru101).
- With `fail-on-unchecked`, the Action marks each unchecked entry, and the step summary lists them (by @rajatkolhapure).

## 0.5.0

- `check` adds `--format text` for human-readable output (default remains `json`), evaluates hexadecimal float
  constants like `0x1.8p0`, fixes unary `+` sign handling on literals (by @nentopro-eng and fixed for `+`), evaluates
  boolean-to-integer casts like `true as i32` (by @Alexander683), translates `@version`/`@author`/`@date`/`@copyright`/
  `@invariant` tags (by @Alexander683), drops `@cond`/`@endcond`/`@parblock`/`@endparblock` wrappers and `@class`
  metadata comments (by @nentopro-eng), and `generate` accepts `--std`.
- GitHub Action adds `fail-on-unchecked` input (default `"false"`).
- On PyPI: `pip install blood-bindgen`.
- `generate` binds pointers to fixed-size arrays, such as `fftw_complex *`: 50 more functions in FFTW. `check` compares
  their length and type.
- `generate` translates more Doxygen: `@code` becomes a Markdown block, `@ref` and `@retval` become text, `@ingroup`
  is left out, `@param [in]` works with the space (by @imanhaikal), `@details`, `@remark`/`@remarks`,
  `@attention`, and `@result` become section lines (by @Alexander683), `@param` handles parameter lists and `...`
  (by @Sinan2114), `\b`/`\em`/`@e` become bold and italics (by @sarthakshetty94), `\n` becomes a real line break
  outside quotes and `@code` blocks (by @zhuzihao0912-ui), `@p`/`@c`/`@a` wrap member accesses like `ctx->fd` and
  `@pre`/`@post`/`@throws`/`@exception`/`@bug`/`@todo` become section lines (by @fredtedt), `@verbatim` blocks become
  plain Markdown fences (by @ketpatil77), `@li`/`\li` become bullet items (by @rcodiamoutou05-bot), `@par` becomes bold
  headings (by @codewithshreyasshetty), `@n` becomes a real line break outside quotes and emails (by @Alexander683),
  and `@link ... @endlink` becomes inline text/code (by @Alexander683).
- `generate` marks deprecated structs, fields, enumerators and constants, as it does with functions.
- `--help` describes every option, and the error for a missing header mentions `--pkg-config`.
- The tests cover 15 more libraries, such as HarfBuzz, libssh and mpv.
- `check` compares the constants of C++ and Objective-C files: `#define`, scalar `constexpr`/`const` and enumerators. It
  leaves contradictory `__asm__` declarations `unchecked` in any order.
- `generate` keeps `typedef`-aligned structs/unions opaque and skips `transparent_union` values when C passes them
  differently from their first member; `abi` tightens stack-passed struct checks.
- `probes` runs constant re-checks and rejection probes in parallel, cutting `test_libraries` time by ~16% with
  identical output.
- `generate` binds function-alias macros (such as `#define EVP_MD_size EVP_MD_get_size`) and enum array parameters.
- `check` adds `--std` (e.g. `c++20`, `c2x`), handles `__asm__` and `#pragma redefine_extname` redeclarations, C++
  character types (`char8_t`, `char16_t`, `char32_t`, `wchar_t`), homonymous C++ structs, and `@target` on macOS.
- `verify` handles multiple C declarations that share one `__asm__` symbol (such as glibc's
  `pthread_mutexattr_getrobust_np` with `-D_GNU_SOURCE`).
- Examples for `expat` (XML parsing with `@c_fn` callbacks) and `libpng` (writing and reading a PNG).
- `check` validates types after `...` in variadic functions, checks non-copyable C++ structs, `static`/`hidden`/unavailable
  declarations, Objective-C object pointers, constant types, and ambiguous struct names across namespaces; the GitHub
  Action isolates Python with `-I`/`-P`, reports malformed arguments cleanly, writes a Markdown table to
  `GITHUB_STEP_SUMMARY`, and supports `warn-on-unchecked` to emit `::warning` annotations.
- `--pkg-config` supports spaced flags (`-I`, `-D`, `-l`, `-include`), non-ASCII paths, user `-D` precedence, and passes
  `-L` folders to `verify --link`; `verify --link` catches missing weak symbols, compiles wrappers with Blood's target
  flags, and handles headers that declare `main`.
- `generate --wrap` handles array parameters (`[n]`, `[static 4]`) and `noreturn` attributes, skips hidden/`register`/`void`
  variables and variadic functions that need a wrapper, puts each ELF wrapper in its own section, and checks wrappers
  with `-O0` as well as `-O3`.
- `generate --variadic` skips duplicate generated names instead of emitting colliding functions.
- `generate --wrap` binds global arrays of arrays, as a pointer to the first element. The doc says the size.
- An example that runs a Lua script.
- `generate` marks deprecated C functions with `Deprecated.` in their docs unless a deprecation note is already there.
  By @shumaimai.
- A second C comment on the same line no longer replaces the documentation above a declaration. By @shi1720.
- `generate` keeps a trailing Doxygen comment on the final enumerator before the closing brace. By @AnkitPandit120.
- A pragma in the header that makes errors of warnings no longer stops `generate` and `check`. By @Anshieee.
- `check` compares the global enumerators of C++ and Objective-C files, also those in `extern "C"`. By @FuzzyLogic112.
- `check` compares C-like Blood `@repr(<int>)` enums against C enums (in signatures, structs, and `--struct`),
  compares shift constants like `1 << 3`, octal literals like `0o755` (by @Alexander683), multiplicative integer
  expressions (`*`, `/`, `%`), and `as`-cast integer constants like `-1 as u32`, reports duplicate `--struct`
  pairs separately from invalid syntax, reports enums without an integer `@repr` as enums instead of undeclared types,
  and notes when a missing function symbol is a variable or macro in the header. By @Alexander683.
- `check --struct` identifies which side (Blood or C) is unknown and suggests a close match, and
  `check --fail-on-unchecked` exits with status 1 when any declaration is `unchecked`. By @Sinan2114.
- `check` evaluates combined bitwise/integer constant expressions (such as `(1 << 0) | (1 << 2)` and `~0u32`), and
  `generate --exclude GLOB` skips matching C declarations (overriding `--allow`). By @SARTH-SINGH.
- The GitHub Action annotates standalone enum entries instead of raising `KeyError`, and `check` compares `usize` and
  `isize` constants. By @fredtedt.
- `generate --dry-run` prints the JSON summary without writing files or requiring `-o`. By @nentopro-eng.
- `generate` binds matrix parameters such as `float m[4][4]` the same way as `float (*m)[4]`.

## 0.4.0

- A GitHub Action runs `check` and marks what is wrong in the pull request.
- Works with Blood 0.0.24 and 0.0.25.
- `check` compares constants with macros and enumerators.
- `check` reads the `extern "C"` functions of C++ and Objective-C files, and no longer leaves the functions of a `.c`
  file `unchecked`.
- `check` takes folders, and says the file and line of each declaration.
- `generate` says which `--allow` patterns match nothing.
- `generate --variadic 'printf=str,f64'` binds variadic functions, for the arguments that you name.
- `generate --wrap` binds global arrays, as a pointer to the first element.
- `verify --link` says which functions the installed library lacks.
- `--pkg-config NAME` takes the flags of a library from `pkg-config`, in `generate` and `check`.
- `verify` checks structs with thousands of values in nested arrays. It rejected them.
- `check` suggests a similar name for a symbol that the header does not have. By @Anshieee.
- `generate` translates the Doxygen commands in the middle of a line, such as `\since 1.2`. By @gravion-ux.
- `generate` keeps comments such as `Count of registered functions.` By @ZZ-ux16.

## 0.3.0

- `--wrap` binds a global variable whose type is an anonymous enum, or a type that a macro renames later. By
  @dmulizhihui.
- `check` no longer takes an Objective-C method for the C function of the same name.
- `check` compares variadic functions, declared with `...` as in `fn open(path: CStr, flags: i32, ...mode: u32)`. If the
  `...` is missing, it says so: on arm64 macOS, C may get wrong values.
- `check` accepts an integer for a C struct that has only that integer, such as the cookies of xcb.
- `check` leaves a callback `unchecked` if C has `void (*)(void)`, which often stands for any function.
- `check` accepts a function that ignores the result, and says so in `not_stated`.
- `check` leaves a `Ptr<CStr>`, or a pointer to a type that is not declared, `unchecked` where C has `void *`. By
  @FuzzyLogic112.

## 0.2.1

- `check` reads structs whose fields have a default value, such as `a: u8 = 255`. It left them unchecked.
- `check` compares the other arguments of a function that takes a Blood closure.

## 0.2.0

### May break your code

- Many signatures changed. A `const T x[]` that was `@ptr mut x: [T]` is now `@ptr x: Option<[T]>`.
- A pointer that C may keep is now C's own pointer. For example, zlib's `deflate` takes
  `Option<std.ffi.MutPtr<z_stream>>`, not `mut Option<z_stream>`: make the stream in C memory. `--pointer` and
  `--array` override the choice.
- Generate your packages again. `verify` can fail on a folder that 0.1.0 wrote.

### New

- `check` compares bindings written by hand with the C header.
- `generate --wrap` binds `static inline` functions, function pointers and global variables through C wrappers.
- `--pointer FUNCTION.PARAM` and `--array FUNCTION.PARAM`.
- Unions, bit-fields, anonymous structs, and constants that are floats or strings with escapes are bound. 0.1.0 left
  them out.
- The comments of the header are copied to the bindings.
- Structs have `T.zero()`.
- Works with Blood 0.0.21 to 0.0.23. `verify` warns about any other version.
- Linux arm64 and macOS arm64, for bindings generated on each.

### Changed

- `generate` fails if only macros were skipped and nothing was bound, and warns when there is no `--lib`.
- A callback that takes or returns a callback keeps its type instead of a `void` pointer. A function whose callback
  returns one that Blood cannot describe is left out.

## 0.1.0

First release, for Blood 0.0.23 on Linux x86-64.

- `generate` writes a Blood package from a C header.
- `verify` compares struct layouts and calling conventions with C.
