# Contributing

The most useful contribution is a C header that blood-bindgen gets wrong.

## Set up

Install clang and Blood 0.0.23, then:

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'
pytest -rs
```

Tests that need Blood or a system library are skipped if it is missing. A skipped test is not a pass.

## Add a case

A case is one file in `tests/headers`. Reduce the header to the few lines that show the problem, and list what must be
left out:

```c
// skipped: p: packed or aligned struct
struct __attribute__((packed)) p { char a; int b; };
int f(struct p *x);
```

`pytest -k NAME` generates the bindings and verifies them against C. Fix the problem, or open the pull request with
only the failing case.

To add a library, add a line to `tests/libraries.txt`.

## Where things are

| Module | Job |
|---|---|
| `header.py` | Reads the header with libclang |
| `model.py` | What the header declares |
| `blood.py` | Everything that depends on Blood's syntax or command line |
| `probes.py` | The C side of the checks |
| `abi.py` | Compares how Blood and clang pass arguments |

## Rules

- If a declaration cannot be translated correctly, leave it out and report why.
- Every fix has a test that fails without it.
- The same input gives the same output, byte for byte.
- One change per pull request.
