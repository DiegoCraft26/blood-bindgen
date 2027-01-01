# Roadmap

Focused on making `blood-bindgen check` and `generate` reliable enough for Blood projects to run in CI.

## v1.0.0 (released 2026-12-31)

- `src/` is 6,706 lines, 4.7% smaller than 0.7.0, with a ceiling in `.github/size.json` enforced by CI.
- `check` drops the numeric methods of Blood and `std.num` (measured unused in 41,721 real constants); comments and their Doxygen translation live in two modules.
- `verify` accepts bindings when two C functions share a symbol; `generate` keeps C `deprecated` messages and names enum parameters in docs; `check` evaluates `.byte(i)` and fails on an unmatched `--only`.

## v0.7.0 (released 2026-12-31)

- One typed evaluator computes the constants of Blood for `check`, tested against Blood itself.
- `check` reports fewer false `incorrect` verdicts, and `generate` and `verify` refuse more wrong or unwritable bindings.
- Doxygen comments are translated by blocks and inline commands; the GitHub Action and the publish job are hardened.

## v0.6 (0.6.0 to 0.6.5, released 2026-12-30)

- `check` evaluates more floating-point methods (`pow`, `rem_euclid`, `lerp`, `fma`, `smoothstep`, `log1p`), float-to-int/float conversions, NaN/infinity comparisons, `std` numeric constants, and unqualified `from_bits`.
- `check` evaluates constant `match` on booleans and block expressions with local `let` bindings.
- `generate` drops the remaining Doxygen metadata, diagram, math, and include directives; translates more aliases (`@arg`, `@throw`, `@raises`, `@seealso`, `@authors`, `@maintainer`, `@important`, `@tip`, `@caution`) and headings.
- GitHub Action adds `std` and `struct` inputs and exposes `ok`, `correct`, `incorrect`, and `unchecked` outputs.

## Next

Measured by running `generate` and `verify` on 1,524 system headers (January 2027): the 982 that generate all pass
`verify`, so the work is in what is left out and in how easy the tool is to start with.

1. **Examples.** A program in `examples/` for each library of `tests/libraries.txt` that can run on the CI: 10 exist,
   about 35 are open work. It is the fastest way for a new user to see the library that they need.
2. **Errors that help.** 432 headers do not parse, almost all for a missing include or folder. The `fix` field should
   name the right one.
3. **Coverage.** Most of what is left out are function-like macros, `static inline` functions without `--wrap` and
   global variables. Take them where a translation is certain, never by guessing: by-value bit-field structs through a
   wrapper, zero-length array fields, macros that only call one function.
4. **Real projects.** Objective-C bindings are the largest part that `check` does not compare in public Blood code.

Each item becomes an issue with a case that was run; ten are open at a time.

## Ecosystem adoption

- Coding agents write most Blood code: make [the skill](skills/blood-bindgen/SKILL.md) easy to find and to install.
- Ready-to-run CI workflow using `DiegoCraft26/blood-bindgen` in active Blood projects that already merged fixes found by `check` (`sudu`, `bloodmagic`, `sherpa-onnx-blood`).
- Later, if users ask: a naming convention for packages of generated bindings, and Windows.

## How we work

1. **One scoped issue per change.** Check open issues labeled `good first issue` or `help wanted`. Comment on the issue to claim it before opening a PR so two people do not duplicate work. A claim is not a reservation: without a PR one hour after the issue was opened, the maintainer solves it.
2. **One change per PR.** Keep diffs small and include a test that fails without the fix.
3. **CI is the gate.** Linux runs automatically on PRs; `ruff check . && ruff format --check .` must pass. If you cannot run Blood tests locally, open the PR anyway and say so.
4. **Fast reviews.** Clean PRs with green CI are merged quickly and credited in `CHANGELOG.md`. Duplicate PRs close in favor of the earliest complete submission with passing tests.
