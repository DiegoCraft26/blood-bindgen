"""Compare how Blood and clang pass every argument and result, as spelled in their LLVM IR."""

import re

ATTRIBUTES = re.compile(
    r"\b(noundef|nonnull|noalias|nocapture|readonly|writeonly|writable|dead_on_unwind|dso_local|"
    r"captures\([^)]*\)|dereferenceable\(\d+\))\s*"
)
INTEGER_REGISTERS = 6  # x86-64 System V


def split(text: str) -> list[str]:
    """Split at top-level commas."""
    parts, depth, current = [], 0, ""
    for c in text:
        depth += (c in "<([{") - (c in ">)]}")
        if c == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += c
    return parts + ([current.strip()] if current.strip() else [])


def normal(text: str) -> str:
    text = ATTRIBUTES.sub("", text)
    text = re.sub(r"\b(byval|sret)\((?:[^()]|\([^()]*\))*\)", r"\1", text)
    text = re.sub(r"%[\w.]+", "", text)
    text = re.sub(r"\bi1 zeroext\b|\bzeroext i1\b|\bzeroext i8\b", "i8 zeroext", text)  # bool
    text = re.sub(r"\bptr\b(?! (?:byval|sret))", "i64", text)  # pointers travel as integers
    return " ".join(text.split())


def declarations(ir: str) -> dict[str, tuple[str, list[str]]]:
    """{function: (result, arguments)}"""
    found = {}
    for m in re.finditer(r'^declare (.*?)@"?([\w.$]+)"?\((.*)\)[^()]*$', ir, re.M):
        arguments = []
        for a in map(normal, split(m[3])):
            # A struct passed as {a, b} uses the same registers as the arguments a, b.
            arguments += split(a[1:-1]) if a.startswith("{") else [a]
        found[m[2]] = normal(m[1]), arguments
    return found


def same(ours, theirs) -> bool:
    if ours is None or theirs is None or ours[0] != theirs[0] or len(ours[1]) != len(theirs[1]):
        return False
    used = 0
    for a, b in zip(ours[1], theirs[1], strict=True):
        # Once the registers run out, clang spells a small struct on the stack as an integer and Blood as byval.
        stacked = used >= INTEGER_REGISTERS and a.startswith("ptr byval") and re.fullmatch(r"i\d+", b)
        if a != b and not stacked:
            return False
        used += bool(re.match(r"i\d+|ptr sret", b))
    return True


def differences(names: list[str], ours: str, theirs: str) -> list[str]:
    a, b = declarations(ours), declarations(theirs)
    return [f"{n}: Blood passes {a.get(n)}, C expects {b.get(n)}" for n in names if not same(a.get(n), b.get(n))]
