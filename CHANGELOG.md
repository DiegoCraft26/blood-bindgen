# Changelog

## Unreleased

- Javadoc `{@linkplain io_close close}` now shows its label as plain text in doc comments, and the target without code formatting when no label is given.

## 1.0.2 (released 2027-01-01)

- Official Windows (x86-64) support for `check`, `generate` and `verify`: LLP64 `long`/`off_t`/`wchar_t` sizes, Win64 ABI bool/struct rules, MSVC C++ constant evaluation, CRLF macro continuations, UTF-8 I/O, and `windows-2025` CI coverage (2,212 tests passing with Blood 0.0.30).

- Doc comments now translate `\::` and `\|` in prose, keeping escaped pipes in Markdown table rows (by @Fl3xiGamer).
- Doc comments keep the text inside HTML `<small>`, `<center>` and `<span>` without the formatting tags (by @77sorryz).
- Doxygen group marks `@{` and `@}` (and `\{` and `\}`) are dropped from doc comments (by @jaxels1).
- Doxygen `@param` and `@tparam` with a colon after the name are formatted as parameter entries (by @jaxels1).
- Doxygen `@return - the size` now renders as `Returns: the size` while `@return -1` keeps its minus sign (by @TPOALOS).
- Doc comments hide inline Doxygen `@anchor` labels outside code examples (by @ihprokinguni2042-crypto).
- Doxygen inline formulas with `@f(` and `@f)` (or `\f(` and `\f)`) now become Markdown code spans in doc comments (by @loaff123).
- Javadoc links such as `{@link io_close}` now show the target as inline code or the supplied label in doc comments (by @rishikrrontala-bot).
- Doxygen `@retval` drops the dash between a return value and its description, as in `@retval 0 - on success` (by @JoelObinnaEze).
- Parameter names keep their array suffix in doc comments, including `out[]` and `out[4]` (by @pxlxn).
- HTML `&mdash;` and `&ndash;` entities now render as `-` in doc comments (by @JoelObinnaEze).
- A struct that ends in another one with a zero-length array is no longer lent as a copy, and `--wrap` leaves out the structs and
  unions that clang and GCC pass in different ways.
- `check` leaves `unchecked`, with the reason, what it cannot compare fairly: a constant that only shares its name with one of an
  unrelated C file, files for two different systems, a function that a macro stubs, and an enum with data.
- Printable ASCII HTML numeric entities such as `&#39;` and `&#x22;` are now decoded in doc comments (by @JoelObinnaEze).
- Javadoc `{@code x}` now renders as inline code in doc comments (by @JoelObinnaEze).
- `generate --wrap` binds functions that take or return a struct with bit-fields or packed members: the wrapper takes it, and
  writes the result, through a pointer.
- `generate --wrap` binds a macro that renames a wrapped function, as `#define twice twice_c`.
- `generate` binds a struct that ends in a zero-length array, without the array and with a line that says so.
- When an include is missing and it is next to the header or above it, the `fix` names the folder to pass with `-I`.
- Added a `pcre` example that reads the groups of a match.
- Doxygen `-#` list items become numbered Markdown items (by @pxlxn).
- HTML comments are hidden in translated documentation outside code examples (by @pxlxn).
- Doc comments drop the dash between a parameter name and its description, as in `@param n - the size` (by @gravion-ux).
- Doxygen parameter names with a leading pointer star now render as the parameter name in doc comments (by @TomTang701).
- Doxygen parameter names may directly follow the direction, as in `@param[in]n` (by @pxlxn).

- Inline HTML code tags with attributes now render as code spans (by @pxlxn).

## 1.0.1 (released 2027-01-01)

- HTML headings from `<h1>` to `<h6>` become Markdown headings in doc comments (by @pxlxn).
- Bold text in `<b>` and `<strong>` tags with attributes now renders in doc comments (by @pxlxn).
- Doc comments render `<kbd>` and `<samp>` as inline code (by @pxlxn).
- Doc comments translate `<del>`, `<s>` and `<strike>` into Markdown strikethrough (by @pxlxn).
- Works with Blood 0.0.26 to 0.0.30: the whole test suite passes with each of them.
- The README is shorter and starts with what `check` finds. Every option and rule is now in `docs/reference.md`.
- Aliases of documented C functions now carry the target's documentation and a line saying which function they rename.
- Function-like macros that only wrap a declared C function are now bound as aliases instead of being skipped.
- Headers with an implicit int declaration now bind their other declarations and report the implicit int variable as skipped.
- Added a `cjson` example that builds and prints a small JSON object with cJSON (by @wuqi296441342).
- generate now names a header that really declares the unknown type, such as sys/types.h for uid_t, and never suggests stdio.h for it (by @nikhiljangid120).
- `check` now evaluates `match` on tuple constants, including binding patterns; nested struct patterns stay unchecked.
- Evaluate match expressions whose final arm binds the matched value, leaving them unchecked when type inference would rely on shadowed bindings.
- Constants that match a struct pattern now get their value instead of staying unchecked.
- `check` now evaluates a `loop` that breaks with a value, as Blood does.
- Struct update literals such as `P { x: 5i32, ..B }` are now evaluated, so constants that use them can be checked.
- `blood-bindgen check` now computes constants that destructure a struct with `let` instead of leaving them unchecked.
- A skill in `skills/blood-bindgen` teaches coding agents to check the C bindings that they write.
- For contributors: `tools/preflight.py` says what would hold a pull request back, and `tools/probe.py` reproduces a case in one command.
- check now evaluates fields of nested tuple constants and tuple elements in array constants.
- `blood-bindgen check` now evaluates == and != on constant arrays and tuples.
- Constants of payload enum type now stay unchecked instead of reaching the checker as an internal variant value (by @JoelObinnaEze).
- blood-bindgen check now evaluates .floor() on float constants.
- `check` now compares a typed float with an untyped float literal, such as `0.1f32 == 0.1` (by @JoelObinnaEze).
- HTML `<p>` in comments now starts a new paragraph (by @SARTH-SINGH and @nikhiljangid120).
- Generated bindings now note when a function result is marked returns_nonnull or _Nonnull.
- Generated bindings now document functions marked noreturn, _Noreturn or [[noreturn]] as not returning.
- Decode HTML entities in translated doc comments (by @SARTH-SINGH).
- `check` now reads sized integer limits such as `std.u32.MAX_U64`, so constants like `(std.u32.MAX_U64 - 1).to_u32()` are checked.
- Doc comments drop `@doxyconfig` lines while code spans, `@code` blocks and Markdown fences remain unchanged (by @JoelObinnaEze).
- HTML links in C comments now become Markdown links (by @SARTH-SINGH).
- HTML `<pre>` blocks in comments become plain code fences, now handling quoted attributes, hyphenated tags and same-line spaces (by @SARTH-SINGH and @nikhiljangid120).
- Doc comments now put a whole name like std::size_t, or a number like -1, in one code span.
- Keep structs with bit-fields unchecked when a pointer-only Blood struct may hold several C records, while still reporting known size or alignment mismatches (by @benjimoa).
- `generate` keeps both bold and italic text when their HTML tags are nested in a comment (by @4onv).
- `check` now compares constants of refined types against the C value.
- `generate` says in the documentation which pointers must not be null, from `nonnull` and `_Nonnull` (by @wuqi296441342).
- `generate` says in the documentation that a result must be used, from `warn_unused_result` and `[[nodiscard]]` (by @wuqi296441342).
- `check` evaluates a constant that uses another one declared after it (by @JoelObinnaEze).
- The GitHub Action writes a SARIF log to the file of its `sarif` input (by @JoelObinnaEze).
- `generate` decodes Doxygen punctuation escapes in prose while keeping Markdown-sensitive escapes intact (by @alarape64).
- `generate` omits Doxygen `@raisewarning` lines from documentation and keeps them in code examples (by @shoubuxiao45-lab).
- `generate` turns HTML list items in comments into Markdown bullets, even when closing tags are omitted (by @alarape64).
- `check` reports mismatched fields before a flexible array and names the array when the fixed fields agree (by @mmelika).
- `generate` turns `<b>` and `<strong>` into bold text and `<i>` and `<em>` into italics in comments (by @4onv).
- `generate` gives the file and line of each skipped declaration in `report.json` and suggests a fix when available (by @mmelika).
- `generate` turns `<tt>`, `<code>` and `<c>` of a comment into code spans and `<br>` into a line break, and drops the backslash of `\%` and `\#` (by @nikhiljangid120).
- `generate` says in the documentation how many elements C declares for an array parameter, and the least for `[static N]`.
- `check` compares the layout of a struct with `@align`, and knows `std.ffi.CNfds`.
- `check` compares struct fields of refined scalar types using their base type (by @mmelika).
- `check --format sarif` prints a log for GitHub code scanning.

## 1.0.0 (released 2026-12-31)

- `check` lists the fields in another order always in the same order.
- `check` no longer evaluates the numeric methods of Blood (`abs`, `max`, `sqrt`, `wrapping_add`...) or `std.num`: a constant that uses one is `unchecked`.
- Internal: Doxygen translation moved to its own module (`doxygen.py`); no output changes.
- `generate` names the C enum of a parameter in its documentation (by @wuqi296441342).
- Internal: shared last-row, pointer and filter helpers; no output changes.
- `verify` accepts correct bindings when two C functions share a symbol through `__asm__` or a macro.
- Internal: one constant compiler for C and C++, and more of the C and Blood type helpers shared between modules.
- `check` evaluates `.byte(i)` on string constants as the UTF-8 byte (by @77sorryz).
- Internal: the reader of C headers has one skip path and `check` one callback comparator; no output changes.
- A test fails if the source of `src` grows in lines or tokens; `.github/size.json` is the ceiling.
- Internal: `verify` writes its temporary packages with one helper; no output changes.
- `generate` keeps the message from a C `deprecated` attribute in the Blood documentation (by @mmelika).
- `check` fails with a usage error when an `--only` pattern matches nothing (by @Kummorrii).
- Internal: one compiler for constants of C and C++, one cursor walk and one filter in `check`; no bindings change.
- `check` reports the same constant mismatch for relative and absolute `--include` paths (by @mmelika).

## 0.7.0

- `verify` rejects wrong array lengths in struct fields, swapped callback arguments and a helper hidden in a comment.
- `generate` reads enum values with clang, and leaves out names that Blood or C cannot write.
- The tests run in parallel with `pytest -n auto`, and the CI fails when it skips a test that it expects to run.
- `tests/test_oracle.py` checks the values of constants against Blood 0.0.25.
- One typed evaluator computes the constants of Blood for `check`. Integers keep their width (`(200u8 << 1).to_u32()` is
  144), a literal takes the type of its place, floats round once, and a name means the constant of its own namespace.
  What Blood 0.0.25 refuses, such as an overflow, stays `unchecked`.
- `check` leaves a constant `unchecked` if Blood computes its function (`sinh`, `ln`, `pow`...) with its own code and the
  last bit may differ.
- `generate` says how many functions are in headers that the given one includes, and so are not bound without `--allow`.
- "header not found" names the header if it is in another folder, such as `/usr/include/x86_64-linux-gnu`.
- A `--pointer` or `--array` that matches nothing lists the pointers of that function.
- The README example of the GitHub Action quotes `struct`, so that a pair with a space works.
- Doxygen inline math such as `@f$x_0@f$` becomes a Markdown code span, also across a line break (by @chiragdhunna).
- Doxygen comments are translated in one pass over blocks and one over each line. Commands inside code spans stay as written, and `@code:`, `{@code x}` and `@name:` of other comment styles are no longer read as Doxygen.
- `check` keeps the sign of a negative constant used by another one, so `const FIRST: i32 = LOW` gives -5 (by @SuNeK9).
- `check` applies the sign to a negative integer literal before its methods, so `-5i32.abs()` gives 5 (by @jamalstingray).
- `check` evaluates indexing and `.len()` on repeated array constants such as `[7i32; 3]` (by @mmelika).
- `check` evaluates `.len()` on string literals and named `str` constants as the byte length (by @Saksham576).
- `check` evaluates `expm1()`, `erf()` and `erfc()` on `f32` and `f64` constants (by @jamalstingray).
- `check` keeps the integer width and signedness of earlier constants in expressions like `(~MASK).to_u32()` (by @jamalstingray).
- `check` leaves guarded `match` constants unchecked instead of using the last token of a guard as the pattern (by @jamalstingray).
- `check` evaluates `match` arms with or-patterns like `1i32 | 2i32 => 1` (by @sar-kaar).
- Keep surrounding text and Markdown code spans when dropping inline Doxygen raw-format blocks such as `@htmlonly` (by @jamalstingray).
- `check` evaluates fields of named tuple constants such as `T.0` and `T.1` (by @mmelika).
- `check` evaluates `minimum()`, `maximum()` and `round_ties_even()` on `f32` and `f64` constants (by @jamalstingray).
- The GitHub Action no longer takes text of a header or a file name for a workflow command in its log.
- `check --format markdown` and the summary of the GitHub Action show text of the bindings as code, so that it cannot add
  links, HTML or mentions to a comment.
- `generate` does not write through symbolic links in the folder of `-o`.
- `check` takes an integer enum of Blood for an `int` parameter of C, and compares the missing variants of a C enum only where C may return them.
- `check` leaves unchecked, not `incorrect`, a slice length that C takes as an `int`, bytes for wider numbers, an integer for a small struct, and `char` with the other sign.
- `check` leaves unchecked, not `correct`, a constant with the bits of C's value in a type of another width, such as 255 for -1.

## 0.6.5

- `check` evaluates field access on inline struct literals like `Point { x: 1i32, y: 2i32 }.x` (by @jamalstingray).

## 0.6.4

- `check` evaluates `.len()` on fixed-size constant arrays and inline array literals (by @SuNeK9).
- `check` evaluates nested `std.num.min`/`max`/`clamp` calls in constant expressions.
- `check` evaluates constant `match` on string literals (with a wildcard arm).

## 0.6.3

- `check` evaluates fixed-size constant arrays and constant-index expressions like `A[0]`.
- `check` evaluates constant struct literals and field access like `P.x`.
- `check` evaluates constant-index access on inline array literals and tuple literals.
- `check` evaluates `std.num.min`/`max`/`clamp` calls in constant expressions.
- README documents the constant-evaluation coverage of `check` including arrays and structs.

## 0.6.2

- `check` evaluates constant `match` over Blood enum variants (comma-separated or multi-line arms), including nested use.
- `check` evaluates `.to_bits()` inside integer arithmetic and comparisons.
- `generate` drops Doxygen structural/conditional directives `@class`, `@file`, `@defgroup`, `@addtogroup`, `@weakgroup`, `@if`, `@ifnot`, `@elseif`, `@else`, and `@endif` lines.
- `check` evaluates `.to_bits()` on non-finite float constants (`NAN`, `INFINITY`, `NEG_INFINITY`).

## 0.6.1

- `check` evaluates `.to_bits()` on `std` float constants and parenthesized float expressions.
- `check` evaluates nested `match`/`if`/block expressions in conditions and match scrutinees.
- `check` evaluates `.to_<int>()` conversions of parenthesized float expressions and preserves integer suffixes on nested `match`/`if`/block results.
- `generate` drops Doxygen `@record`, `@field`, `@idlexcept`, `@collaborationgraph`, `@inheritancegraph`, `@showinlinesource`, `@xrefitem`, and their `hide*` variants.
- `check` evaluates `.to_f32()`/`.to_f64()` on parenthesized integer expressions inside mixed constant expressions.
- `check` evaluates nested constant `match`, `if`, and block expressions inside arithmetic/comparisons; fixes bool `let` bindings in blocks and evaluates trailing `if` branches as Blood 0.0.25 does.
- `check` evaluates parenthesized integer-to-float conversions in mixed constant expressions.

## 0.6.0

- `check` evaluates constant `match` on typed integers, signed-integer `.unsigned_abs()`, and mixed int/float expressions after `.to_<type>()` conversions.
- `check` now leaves non-exhaustive boolean `match` expressions (without both arms or `_`) unchecked, matching Blood.
- `generate` drops Doxygen `@relatesalso`, `@concept`, `@satisfies`, `@verifies`, `@requirement`, reference/enum/graph/date/file-info markers and handles `@subparagraph`/`@subsubparagraph` headings.
- `generate` drops Doxygen `@mermaid ... @endmermaid` blocks and `@mermaidfile`/`@plantumlfile` lines.
- `generate` maps Doxygen `@seealso` to `See also:` (by @Fr0styBox).
- `generate` drops Doxygen `@qualifier`, `@raisevalue`, and `@vhdlflow` directives (by @nikhiljangid120).
- `generate` drops Doxygen `@startdot ... @enddot` diagram blocks (by @nikhiljangid120).
- `generate` drops Doxygen `@secreflist ... @endsecreflist` blocks (by @nikhiljangid120).
- `generate` drops Doxygen `@f[ ... @f]` display math blocks (by @Alexander683).
- The GitHub Action normalizes CRLF to one space in Markdown table cells (by @crick137).
- `generate` drops Doxygen `@f{env}{ ... @f}` LaTeX math environment blocks (by @Alexander683).
- `generate` keeps Doxygen `@noexcept`, `@noreturn`, and `@nullptr` intact instead of splitting at `@n` (by @DushsK).
- `generate` maps Doxygen `@throw` and `@raises` to `Throws:` (by @nikhiljangid120).
- `generate` translates Doxygen `@arg` like `@param` (by @nikhiljangid120).
- `generate` drops Doxygen `@refitem` and `@emoji` directives (by @nikhiljangid120).
- `generate` translates Doxygen `@subsubsubsection` and `@paragraph` to Markdown headings (by @nikhiljangid120).
- `generate` translates Doxygen `@authors`, `@maintainer`, `@important`, `@tip`, and `@caution` to Markdown labels.
- `generate` drops Doxygen metadata directives `@mainpage`, `@page`, `@subpage`, `@def`, `@fn`, `@var`, `@struct`,
  `@typedef`, `@enum`, `@union`, `@category`, `@protocol`, `@interface`, `@property`, `@dir`, `@namespace`, `@package`,
  `@module`, `@copybrief`, `@copydetails`, `@publicsection`, `@protectedsection`, `@privatesection`, `@bibliography`,
  `@line`, `@verbinclude`, `@htmlinclude`, `@latexinclude`, `@rtfinclude`, `@docbookinclude`, `@xmlinclude`,
  `@maninclude`, `@includelineno`, `@snippetlineno`, `@includedoc`, `@snippetdoc`, `@pure`, `@override`, `@final`,
  `@abstract`, `@sealed`, `@newpage`, `@addindex`, `@noop`, `@related`, `@relatedalso`, `@extends`, and `@implements`.
- `generate` drops Doxygen `@mscfile`, `@dotfile`, and `@diafile` lines and `@startuml ... @enduml` blocks.
- `action.yml` adds `std` and `struct` inputs to pass `--std` and repeatable `--struct` pairs to `check`.
- `action.yml` exposes `ok`, `correct`, `incorrect`, and `unchecked` outputs and writes them to `GITHUB_OUTPUT`.
- `check` evaluates NaN and infinity comparisons on typed floating-point constants.
- `check` evaluates constant `match` expressions on booleans and block expressions with local `let` bindings.
- `check` evaluates `std.<int>.MIN` / `MAX` constants and `std.f32`/`std.f64` math, range, and special constants.
- `check` accepts unqualified `f32.from_bits(...)` and `f64.from_bits(...)` constants and rejects mismatched float suffixes.
- `check` evaluates `pow`, `rem_euclid`, `lerp`, `fma`, `smoothstep`, and `log1p` on floating-point constants.
- `check` evaluates float `.to_<int>()`, `.to_f32()`, and `.to_f64()` constant conversions.
- `check` applies the minus in `-1.5f64.abs()` before calling the method, matching Blood 0.0.25 (by @mmelika).
- `action.yml` adds optional `only` and `exclude` inputs to pass `--only`/`--exclude` globs to `check` (by
  @nikhiljangid120).
- `action.yml` adds an optional `summary` input to disable writing `GITHUB_STEP_SUMMARY` (by @nikhiljangid120).
- `generate` drops Doxygen `@callgraph`, `@callergraph`, `@hidecallgraph`, and `@hidecallergraph` directives (by
  @nikhiljangid120).
- `generate` omits Doxygen `@xmlonly` and `@manonly` blocks from docs while keeping them in code examples (by
  @nikhiljangid120).
- `generate` omits Doxygen `@msc` diagram blocks from docs while keeping them in code examples (by @Alexander683).
- `generate` omits Doxygen `@rtfonly` and `@docbookonly` blocks from docs while keeping them in code examples (by
  @sar-kaar).
- `check` evaluates `.sin()`, `.cos()`, `.tan()`, `.asin()`, `.acos()`, `.atan()`, `.atan2()`, `.sinh()`, `.cosh()`,
  and `.tanh()` on floating-point constants (by @mmelika).
- `check --format markdown --quiet` shows only failing declarations and writes nothing to stdout on success (by
  @jamalstingray).
- `generate` omits Doxygen `@htmlonly` and `@latexonly` blocks from docs while keeping them in code examples.
- `action.yml` adds an optional `allow-unchecked` input to pass `--allow-unchecked` globs to `check`.
- `generate` drops Doxygen `@hideinitializer`, `@showinitializer`, `@nosubgrouping`, and `@tableofcontents` markers.
- `check` evaluates `.clamp()`, `.fract()`, `.signum()`, and `.copysign()` on floating-point constants.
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
