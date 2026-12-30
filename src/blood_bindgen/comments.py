"""Which comment documents which declaration: a missing one is better than a wrong one."""

import bisect
import re
import textwrap
from collections import Counter, defaultdict

from clang.cindex import AvailabilityKind
from clang.cindex import CursorKind as K

# Strings and numbers are matched so that a `//` in one, or the `'` of `1'000`, does not hide a comment.
TOKEN = re.compile(
    rb"""//(?:\\\r?\n|[^\n])*|/\*.*?\*/|"(?:\\(?:\r\n|.)|[^"\\\n])*"|\b\d(?:'?\w)*|'(?:\\(?:\r\n|.)|[^'\\\n])*'""",
    re.S,
)
DOXYGEN = re.compile(r"/\*\*(?!\*)|/\*!|///(?!/)|//!")
TRAILING_ONLY = re.compile(r"(/\*[*!]|//[/!])<")
# A comment with one of these is about a file or a group.
GROUP = re.compile(r"[@\\]([{}]|(file|class|defgroup|addtogroup|weakgroup)\b)")
LICENSE = re.compile(r"SPDX-License|Copyright\s*(\(c\)|©|\d{4})", re.I)
# A directive or a prototype that somebody commented out.
CODE = re.compile(r"\s*(#\s*(define|undef|include|if|ifn?def|endif)\b.*|[\w *]+\([^()]*\)\s*;\s*)")
# The one line that heads a list (`Painting functions`) or leans on the one before (`Also ...`).
LIST = re.compile(
    r"(The following|These|This was added in|Also)\b.*|(Utility )?(Functions|Routines)\b.*"
    r"|(?!(?:Count|Number) of )(\S+ ){0,6}(functions|routines)(\.| \(.*\)|, .*)?"
)
# A first line about several: `Three color definitions`, `Data structures`.
SEVERAL = re.compile(
    r"(The following|Two|Three|Four) (\w+ ){0,2}(structures|structs|definitions|types|constants|macros)\b"
    r"|Data structures\b"
)
# A comment about several members, not only the one right under it.
THESE = re.compile(r"\bthese\s+(fields|values|variables|members)\b", re.I)
# A divider between two parts of a list.
DIVIDER = re.compile(r"\b[Tt]hose below\b")
# A macro alone on its line that opens or closes a region is not part of the next declaration.
REGION = re.compile(rb"\w*(BEGIN|END)\w*\s*(\(.*\))?")
RULE = re.compile(r"[-=*#~_+/\\ ]{3,}")
BANNER = re.compile(r"[-=*#~_+/]{5}")
TITLED = {
    "return": "Returns:",
    "returns": "Returns:",
    "result": "Returns:",
    "details": "Details:",
    "note": "Note:",
    "remark": "Note:",
    "remarks": "Note:",
    "attention": "Attention:",
    "warning": "Warning:",
    "deprecated": "Deprecated:",
    "since": "Since:",
    "version": "Version:",
    "author": "Author:",
    "date": "Date:",
    "copyright": "Copyright:",
    "invariant": "Invariant:",
    "pre": "Precondition:",
    "post": "Postcondition:",
    "throws": "Throws:",
    "exception": "Throws:",
    "bug": "Bug:",
    "todo": "Todo:",
    "see": "See also:",
    "sa": "See also:",
}
FENCE = re.compile(r"(?<!\w)[@\\](?:(code)(?:\{\.?([\w+-]*)[^}\n]*\})?|(verbatim|endcode|endverbatim))(?!\w)")
# Notes for the authors of the library: from `@internal` to `@endinternal`, or to the end of the comment.
# The command may follow a line break (`\\n`), but `@@internal` and `me@internal.org` are text.
MARK = r"(?:(?<![\w@\\])|(?<=[@\\]n))[@\\]"
END_INTERNAL = re.compile(rf"{MARK}(?P<end>end)internal\b[ \t]*")
# Markdown code is matched so that a command in it does not start a note.
MARKDOWN_FENCE = r"^[ \t]*(?P<fence>`{3,}(?=[^`\n]*$)|~{3,})"
INTERNAL = re.compile(
    rf"{MARKDOWN_FENCE}.*?(?:^[ \t]*(?P=fence)|\Z)"
    r"|(?<!`)(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\n).)*?(?<!`)(?P=ticks)(?!`)"
    rf"|(?P<mark>{MARK}(?P<end>end)?internal\b[ \t]*)",
    re.S | re.M,
)
# `@ref name "text"`, `[text](@ref name)`, and `@link target [label] @endlink`. A text may go on in the next line.
REF = r"""[@\\]ref\s+((?:::|\#)?\w+(?:(?:::|\#|\.|->)\w+)*(?:\(\))?)(?:[ \t]+"([^"\n]+(?:\n[^"\n]+)?)")?"""
LINK = re.compile(rf"\[([^\[\]]+)\]\({REF}\)")
DOXY_LINK = re.compile(
    r"(?<![\w`])[@\\]link\s+((?:(?![@\\]endlink\b)\S)+)\s+((?:(?![@\\](?:end)?link\b)[\s\S])*?)[@\\]endlink(?!\w)"
)
REF = re.compile(rf"(?<![\w`]){REF}")


def kind(c) -> K | None:
    try:
        return c.kind
    except ValueError:  # an attribute that these Python bindings do not know, such as flag_enum
        return None


class Source:
    """One C file, split into lines of code and comments. Offsets are in bytes, as in libclang."""

    def __init__(self, path: str):
        with open(path, "rb") as f:
            data = f.read() + b"\n"
        self.starts = [0] + [m.end() for m in re.finditer(rb"\n", data)]
        code = bytearray(data)
        self.on: dict[int, list] = defaultdict(list)  # line -> (start, end, text) of each comment that starts there
        self.first: dict[int, tuple] = {}  # line -> the first of them
        self.first_ending: dict[int, tuple] = {}  # line -> the first comment that ends there
        for m in TOKEN.finditer(data):
            if m[0][:1] != b"/":
                continue
            code[m.start() : m.end()] = re.sub(rb"[^\n]", b" ", m[0])
            try:
                comment = m[0].decode()
            except UnicodeDecodeError:
                if re.search(rb"[\x80-\xff]{2}", m[0]):
                    continue  # not Latin-1: better no comment than a garbled one
                comment = m[0].decode("latin-1")
            c = (m.start(), m.end(), comment.replace("\r\n", "\n"))
            self.on[self.line(c[0])].append(c)
            self.first.setdefault(self.line(c[0]), c)
            self.first_ending.setdefault(self.line(c[1] - 1), c)
        self.data, self.code, self.raw = data, bytes(code), data.split(b"\n")
        self.lines = [line.strip() for line in self.code.split(b"\n")]
        self.preprocessor, continued = set(), False
        for i, line in enumerate(self.lines):
            if continued or line.startswith(b"#"):
                self.preprocessor.add(i)
            continued = i in self.preprocessor and line.endswith(b"\\")

    def line(self, offset: int) -> int:
        return bisect.bisect_right(self.starts, offset) - 1

    def column(self, offset: int) -> int:
        return len(self.data[self.starts[self.line(offset)] : offset].expandtabs())

    def blank(self, i: int) -> bool:
        return i >= len(self.raw) or not self.raw[i].strip()

    def alone(self, c) -> bool:
        """Nothing but the comment on its lines."""
        end = self.code.find(b"\n", c[1])
        return not (
            self.code[self.starts[self.line(c[0])] : c[0]].strip()
            or self.code[c[1] : end if end >= 0 else len(self.code)].strip()
        )

    def above(self, line: int) -> list[str]:
        """The comment that touches the line from above: one block, or a run of `//` lines."""
        found, i, column = [], line - 1, -1
        while (c := self.first_ending.get(i)) and self.alone(c) and not TRAILING_ONLY.match(c[2]):
            if self.continued(self.line(c[0])):
                break
            if c[2].startswith("/*"):
                return found or [c[2]]
            # A `//` line under the `//` of some code, in the same column, continues that one.
            if self.column(c[0]) != column:  # else the line below already looked
                top, column = i - 1, self.column(c[0])
                while (p := self.first_ending.get(top)) and p[2].startswith("//") and self.column(p[0]) == column:
                    if not self.alone(p):
                        return found[::-1]
                    top -= 1
            found.append(c[2])
            i -= 1
        return found[::-1]

    def continued(self, i: int) -> bool:
        """Line `i` is still part of the preprocessor line above."""
        return i - 1 in self.preprocessor and self.lines[i - 1].endswith(b"\\")

    def after(self, end: int, closers: bytes) -> tuple[list[str], int]:
        """The comment after the code on the line where the declaration ends, and that line."""
        line = self.line(end)
        stop = self.code.find(b"\n", end)
        rest = self.code[end : stop if stop >= 0 else len(self.code)]
        # The first of `closers` that the line has: `;` before `,` for a field, unless its comment follows the `,`.
        found = next((i for i in map(rest.find, closers) if i >= 0), -1)
        comma = rest.find(b",") if b"," in closers else -1
        if comma >= 0 and re.match(rb"\s*/[/*]", self.data[end + comma + 1 : end + len(rest)]):
            found = comma
        if found >= 0 and rest[found] == ord("}"):
            brace = end + found
            for start, stop, text in self.on.get(line, ()):
                if (
                    end <= start < stop <= brace
                    and TRAILING_ONLY.match(text)
                    and not self.data[end:start].strip()
                    and not self.data[stop:brace].strip()
                ):
                    return [text], line
        if found >= 0:
            end += found + 1
        elif closers and not rest.strip():
            end = self.starts[line] + len(self.code[self.starts[line] : end])
        elif closers:  # the terminator is further down, unless something else starts first
            later = re.compile(b"[" + closers + b"{;]").search(self.code, end)
            if later and later[0] in closers:
                end, line = later.end(), self.line(later.start())
        c = next((c for c in self.on.get(line, ()) if c[0] >= end), None)
        if not c or self.data[end : c[0]].strip():
            return [], line
        if self.line(c[1] - 1) > line and self.code[c[1] : self.code.find(b"\n", c[1])].strip():
            return [], line  # it ends next to other code
        texts, i = [c[2]], self.line(c[1] - 1) + 1
        while (n := self.first.get(i)) and self.alone(n) and n[2].startswith("//") and c[2].startswith("//"):
            if self.column(n[0]) != self.column(c[0]):
                break
            texts.append(n[2])
            i += 1
        return texts, line

    def run(self, line: int) -> bool:
        """Another declaration follows with no blank line, so a comment above may be about both."""
        c = self.first.get(line)
        i = self.line(c[1] - 1) + 1 if c else line + 1  # past a trailing comment of several lines
        while (c := self.first.get(i)) and self.alone(c):
            i = self.line(c[1] - 1) + 1
        if self.blank(i) or not self.lines[i] or self.lines[i].startswith(b"}"):
            return False
        return i not in self.preprocessor or re.match(rb"#\s*define\b", self.lines[i]) is not None

    def names_next(self, line: int, words: str) -> bool:
        """The comment also names the constant on the next line."""
        i = line + 1
        name = re.match(rb"(?:#\s*define\s+)?(\w+)", self.lines[i]) if i < len(self.lines) else None
        return name is not None and re.search(rf"\b{name[1].decode()}\b", words) is not None

    def beginning(self, offset: int) -> int:
        """The first line of the declaration: `typedef`, an attribute or a return type may be higher."""
        i = self.line(offset)
        if i in self.preprocessor:
            return i
        while i and self.lines[i - 1] and i - 1 not in self.preprocessor:
            if self.lines[i - 1].endswith((b";", b"{", b"}", b",")) or REGION.fullmatch(self.lines[i - 1]):
                break
            i -= 1
        return i

    def shared(self, start: int, end: int) -> bool:
        """Another enumerator or field is on the same line, so a comment above is not only about this one."""
        before = self.code[self.starts[self.line(start)] : start].rstrip()
        stop = self.code.find(b"\n", end)
        after = self.code[end : stop if stop >= 0 else len(self.code)]
        while (bare := re.sub(rb"\([^()]*\)", b"", after)) != after:  # commas of a macro's arguments
            after = bare
        return before.endswith((b",", b";")) or re.match(rb"[^,;{}]*[,;]\s*[^\s}]", after) is not None

    def below(self, line: int) -> list[str]:
        """A comment under a function, as in zlib, unless it is one line at the margin, likely about something else."""
        c = self.first.get(line + 1)
        if not c or not c[2].startswith("/*") or not self.alone(c) or not ("\n" in c[2] or self.column(c[0])):
            return []
        return [c[2]] if self.blank(self.line(c[1] - 1) + 1) else []


def text(comments: list[str]) -> list[str]:
    """The lines of a comment, without its markers."""
    lines = []
    for c in comments:
        if c.startswith("//"):
            lines.append(re.sub(r"^//[/!]?<?", "", re.sub(r"\\\n", " ", c)))
            continue
        body = re.sub(r"^\**!?<?|\*+$", "", c[2:-2]).split("\n")
        rest = [x for x in body[1:] if x.strip()]
        if rest and all(x.lstrip().startswith("*") for x in rest):
            body[1:] = [re.sub(r"^\s*\*+", "", x) for x in body[1:]]
        lines += [body[0].strip(), *textwrap.dedent("\n".join(body[1:])).splitlines()]
    return lines


def clean(lines: list[str]) -> str:
    # One space after the marker is not indentation.
    if all(x.startswith(" ") for x in lines if x.strip()):
        lines = [x[1:] for x in lines]
    out: list[str] = []
    hidden = False
    for code, some in blocks(lines):
        if not code:
            some, hidden = public(some, hidden)
        elif hidden:
            continue
        for line in some if code else translated(some):
            if code or line or (out and out[-1]):
                out.append(line)
    doc = "\n".join(out).rstrip()
    # `/* 3 */` only repeats the value, `J M D` needs the legend of its table, and `IMP: R-1-2` is sqlite's index.
    return "" if re.fullmatch(r"\d+|([A-Z] +)*[A-Z]|IMP: R-\d+-\d+", doc) else doc


def printable(line: str) -> str:
    """A control character or a Unicode line break must not end the `///` line."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]", " ", line).rstrip()


def blocks(lines: list[str]):
    """(is code, lines) of each comment part. Doxygen code and verbatim blocks become Markdown fences."""
    code, part = None, []
    for line in lines:
        start = 0
        for m in FENCE.finditer(line):
            tag = m[1] or m[3]
            if (code and tag != f"end{code}") or (not code and tag.startswith("end")):
                continue  # only the matching end command closes an example
            before = line[start : m.start()]
            if before.strip():
                part.append(printable(before.strip() if start else before))
            if code:
                yield True, [*part, "```"]
                code, part = None, []
            else:
                yield False, part
                language = (m[2] or "c") if tag == "code" else ""
                code, part = tag, [f"```{language}"]
            start = m.end()
        if not start:
            part.append(printable(line))
        elif rest := line[start:].strip():
            part.append(printable(rest))
    yield bool(code), [*part, "```"] if code else part


def public(lines: list[str], hidden: bool = False) -> tuple[list[str], bool]:
    """The lines outside `@internal` notes, and whether a note is still open after them."""
    joined, marks, at, inside = "\n".join(lines), [], 0, hidden
    while m := (END_INTERNAL if inside else INTERNAL).search(joined, at):
        at = m.end()
        if inside or m["mark"]:
            inside = not m["end"]
            marks.append((m.start(), m.end(), inside))
    out, offset = [], 0
    for line in lines:
        kept, start, marked = "", 0, hidden
        while marks and marks[0][0] <= offset + len(line):
            begin, end, opens = marks.pop(0)
            kept += "" if hidden else line[start : begin - offset]
            hidden, start, marked = opens, end - offset, True
        kept += "" if hidden else line[start:]
        if kept.strip() or not marked:
            out.append(kept.rstrip() if marked else kept)
        offset += len(line) + 1
    return out, hidden


def line_breaks(lines: list[str]) -> list[str]:
    """Doxygen `\\n` and `@n` as line breaks, except in quotes: `"\\n"` and `'\\n'` are C literals, not commands.

    Fenced blocks never reach here: `blocks` keeps them apart.
    """
    out, quote, joined, offset = [], None, "\n".join(lines), 0
    for line in lines:
        indent = line[: len(line) - len(line.lstrip())]
        parts, part, i = [], "", 0
        while i < len(line):
            ch = line[i]
            if quote:
                part += ch
                if ch == "\\" and i + 1 < len(line):  # `\"` does not end the quote
                    part, i = part + line[i + 1], i + 2
                else:
                    quote, i = None if ch == quote else quote, i + 1
                continue
            # `\note`, `@note` and their kin are commands of their own; `user@name` is not `@n`.
            if (
                ch in ("\\", "@")
                and not (ch == "@" and i and (line[i - 1].isalnum() or line[i - 1] == "_"))
                and line[i + 1 : i + 2] == "n"
                and not re.match(r"(?:ote|ame|amespace|ewpage|osubgrouping)\b", line[i + 2 :])
            ):
                parts, part, i = [*parts, part], "", i + 2
                continue
            if ch == "\\" and i + 1 < len(line):  # `\\n` is a literal, and `\"` opens no quote
                part, i = part + line[i : i + 2], i + 2
                continue
            if ch == "@" and line[i + 1 : i + 2] == "@":  # `@@n` is an escaped `@`
                part, i = part + "@@", i + 2
                continue
            # A quote with no closing one after it, and the `'` of `don't`, quote nothing.
            if ch in "\"'`" and not (ch == "'" and i and line[i - 1].isalnum()) and ch in joined[offset + i + 1 :]:
                quote = ch
            part, i = part + ch, i + 1
        parts.append(part)
        offset += len(line) + 1
        if len(parts) == 1:
            out.append(line)
            continue
        # The break replaces the spaces around it; the new line keeps the indent of the old.
        parts = [parts[0].rstrip(), *(indent + p.strip() if p.strip() else "" for p in parts[1:])]
        # A break at either end is the break to the next line, which the lines already have:
        # `First.\n` above `Second.` is two lines, not three. `\n\n` still leaves a blank one.
        breaks = len(parts) - 1
        if not parts[0].strip():
            parts = parts[1:]
        if len(parts) > 1 and not parts[-1].strip():
            parts = parts[:-1]
        out += parts if parts != [""] or breaks > 1 else []  # a line that is only `\n` is no line at all
    return out


def without_diagrams(lines: list[str]) -> list[str]:
    """Drop image directives and complete Dot blocks, keeping text after an unmatched opener."""
    out: list[str] = []
    start = None
    fence = None
    for line in lines:
        if fence:
            out.append(line)
            if line.lstrip().startswith(fence):
                fence = None
            continue
        if match := re.match(MARKDOWN_FENCE, line):
            fence = match["fence"]
        if re.match(r"\s*[@\\]image\b", line):
            continue
        if re.match(r"\s*[@\\]dot\b", line):
            start = len(out)
        out.append(line)
        if start is not None and re.search(r"(?:^|\s)[@\\]enddot\s*$", line):
            del out[start:]
            start = None
    return out


def translated(lines: list[str]) -> list[str]:
    """Lines of text, with the Doxygen commands that we know in Markdown."""
    out: list[str] = []
    prose: list[str] = []
    fence = None
    for line in public(lines)[0]:
        if fence:
            out.append(line)
            if line.lstrip().startswith(fence):
                fence = None
        elif match := re.match(MARKDOWN_FENCE, line):
            out.extend(translated_prose(prose))
            prose = []
            fence = match["fence"]
            out.append(line)
        else:
            prose.append(line)
    return out + translated_prose(prose)


def translated_prose(lines: list[str]) -> list[str]:
    """Translate Doxygen commands outside literal Markdown blocks."""
    lines = without_diagrams(line_breaks(lines))
    out: list[str] = []
    # A Doxygen command after some text starts a line of its own, so the
    # translations below see it as they see one at the start of a line.
    # The command must follow whitespace, so an `@` or `\` inside a word,
    # such as an email address, stays where it is.
    split = []
    for line in lines:
        indent = line[: len(line) - len(line.lstrip())]
        parts, start = [], 0
        for m in re.finditer(rf"\s+(?=[@\\](t?param|retval|li|{'|'.join(TITLED)})\b)", line):
            before = line[: m.start()]
            if not re.search(r"[A-Za-z0-9]", before):
                # A bullet alone before the command, as in `* @param s ...`:
                # no split, and the bullet goes so the command still translates.
                if before.strip() in ("*", "-"):
                    start = m.end()
                continue
            if m[1] in ("return", "returns", "result") and not (
                before.rstrip()[-1:] in ".!?;" or re.search(r"[@\\]t?param\b", before)
            ):
                # `if @return == 0` talks about the value, not a Returns line.
                continue
            parts.append(line[start : m.start()])
            start = m.end()
        parts.append(line[start:])
        split += [parts[0], *(indent + part for part in parts[1:])]
    for line in split:
        # Doxygen grouping/wrapper/metadata markers that carry no user-facing documentation.
        if re.match(
            r"\s*[@\\](?:ingroup|cond|endcond|parblock|endparblock|relates|memberof|overload|anchor|headerfile|license|name|copydoc|cite|example|include|snippet|test)\b",
            line,
        ):
            continue
        if RULE.fullmatch(line.strip()):
            line = ""
        line = re.sub(r"^(\s*)[@\\](?:brief|short)\s+", r"\1", line)
        line = re.sub(r"^(\s*)[@\\]li\b\s+", r"\1- ", line)
        # `@par Title` is a heading; a bare `@par` is a paragraph break.
        line = re.sub(r"^(\s*)[@\\]par\s+(.+?)\s*$", r"\1**\2**", line)
        line = re.sub(r"^\s*[@\\]par\s*$", "", line)
        line = re.sub(
            r"^(\s*)[@\\]((?:sub){0,2})section\s+\S+\s+(.+?)\s*$",
            lambda m: f"{m[1]}{'#' * (2 + len(m[2]) // 3)} {m[3]}",
            line,
        )
        line = re.sub(r"^(\s*)[@\\]t?param(?:\s*\[[\w, ]+\])?\s+(\w+(?:,\w+)*|\.\.\.)\s+(?=\S)", r"\1`\2`: ", line)
        line = re.sub(r"^(\s*)[@\\]retval\s+(?:#|::)?([^\s:]+):?$", r"\1Returns `\2`", line)
        line = re.sub(r"^(\s*)[@\\]retval\s+(?:#|::)?([^\s:]+):?\s+", r"\1Returns `\2`: ", line)
        line = re.sub(rf"^(\s*)[@\\]({'|'.join(TITLED)})\b", lambda m: m[1] + TITLED[m[2]], line)
        line = re.sub(r'(?<!\w)[@\\][acp] ("[^"\n]*"|\'[^\'\n]*\'|\*?\w+(?:(?:\.|->)\w+)*)', r"`\1`", line)
        line = re.sub(r"(?<!\w)[@\\]b (\w+(?:-\w+)*)", r"**\1**", line)
        out.append(line)
    # Match code spans first so their contents stay literal, including across lines.
    text = re.sub(
        r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)|(?<!\w)[@\\](?:em|e|i) (\w+(?:-\w+)*)",
        lambda m: m[0] if m[1] else f"*{m[2]}*",
        "\n".join(out),
        flags=re.S,
    )
    text = LINK.sub(r"\1", text)
    text = DOXY_LINK.sub(lambda m: m[2].strip() or f"`{m[1].lstrip(':#')}`", text)
    return REF.sub(lambda m: m[2] or f"`{m[1].lstrip(':#')}`", text).split("\n") if out else []


def said(comments: list[str]) -> list[str]:
    """The lines of a comment that say something."""
    return [x.strip() for x in text(comments) if x.strip() and not RULE.fullmatch(x.strip())]


def heading(comments: list[str]) -> bool:
    """A comment about a file, a group or a section, not about one declaration."""
    joined, words = "\n".join(comments), said(comments)
    framed = len(words) <= 2 and BANNER.search(joined) is not None
    code = len(words) == 1 and CODE.fullmatch(words[0]) is not None
    several = bool(words) and SEVERAL.match(words[0]) is not None
    return framed or code or several or any(x.search(joined) for x in (GROUP, LICENSE, DIVIDER))


def describe(source: Source, cursor, kind: str) -> str:
    start, end = cursor.extent.start.offset, cursor.extent.end.offset
    member = kind in ("field", "constant") and cursor.kind != K.MACRO_DEFINITION
    # A macro may declare many at once: its comments are about all of them.
    written = source.data[source.starts[source.line(start)] : source.data.find(b"\n", end)]
    if member and not re.search(rb"\b%b\b" % cursor.spelling.encode(), written):
        return ""
    first = source.beginning(start)
    closers = {"function": b";", "typedef": b";", "field": b";,", "constant": b",}"}.get(kind, b"")
    if cursor.kind == K.MACRO_DEFINITION:
        closers = b""
    trailing, line = source.after(end, closers) if kind != "struct" else ([], source.line(end))
    # A column of a table, as in `Table Name      NULL`, or the end of a bracket that spans lines.
    if trailing and re.search(r"^/[/*]<?\s*\)|[\w)] {3,}[\w(]", trailing[0]) and len(trailing) == 1:
        trailing = []
    above = [] if member and source.shared(start, end) else source.above(first)
    lines = said(above)
    if above and not DOXYGEN.match(above[0]) and kind != "struct" and source.run(line):
        words = "\n".join(lines)
        named = re.search(rf"\b{re.escape(cursor.spelling)}\b", words)
        if named and kind == "constant":  # "Flags for f(): A, B" heads them all
            named = not source.names_next(line, words)
        if not named and (kind == "constant" or len(lines) == 1 or trailing):
            above = []
    listing = kind in ("function", "constant") and len(lines) == 1 and LIST.fullmatch(lines[0])
    # "these fields" above a field that has its own comment heads the others too.
    if listing or heading(above) or (trailing and THESE.search(" ".join(lines))):
        above = []
    if kind == "function" and not above and not trailing:
        above = source.below(line)
    parts = [clean(text(x)) for x in (above, trailing) if not heading(x)]
    return "\n".join(p for p in parts if p)


def collect(tu, typedefs: dict[str, str], fields: dict[int, tuple], names: set[str], records: dict) -> dict[tuple, str]:
    """{(kind, name) or ("field", struct, field): text}, for the functions, constants and structs in `names`."""
    sources: dict[str, Source] = {}
    docs: dict[tuple, str] = {}
    deprecated: set[tuple] = set()

    def add(key: tuple, cursor, kind: str):
        file = cursor.extent.start.file
        if not file or key[1] not in names:
            return
        if cursor.availability == AvailabilityKind.DEPRECATED:
            deprecated.add(key)
        if key in docs:
            return
        if file.name not in sources:
            sources[file.name] = Source(file.name)
        if found := describe(sources[file.name], cursor, kind):
            docs[key] = found

    def walk(c, owner: str):
        if kind(c) == K.FUNCTION_DECL:
            add(("function", c.spelling), c, "function")
        elif kind(c) == K.VAR_DECL:  # documents the getter of --wrap, which has the name of the variable
            add(("function", c.spelling), c, "field")
        elif kind(c) == K.MACRO_DEFINITION:
            docs.pop(("constant", c.spelling), None)  # the last `#define` is the one that counts
            add(("constant", c.spelling), c, "constant")
        elif kind(c) == K.ENUM_DECL:
            for e in c.get_children():
                if kind(e) != K.ENUM_CONSTANT_DECL:
                    continue
                add(("constant", e.spelling), e, "constant")
        elif kind(c) in (K.STRUCT_DECL, K.UNION_DECL):
            # `records`: struct USR -> Blood name. One that was not read must not document another of the same name.
            name = records.get(c.get_usr(), "")
            if c.is_definition():
                add(("struct", name), c, "struct")
                for child in c.get_children():
                    walk(child, name)
        elif kind(c) == K.FIELD_DECL:
            # A nameless record has another name in the bindings, or its fields joined the parent.
            add(fields.get(c.hash, ("field", owner, c.spelling)), c, "field")

    children = list(tu.cursor.get_children())
    for c in children:
        walk(c, "")
    # A typedef documents a struct that has no comment of its own, such as an opaque one.
    for c in children:
        if c.kind == K.TYPEDEF_DECL:
            d = c.underlying_typedef_type.get_canonical().get_declaration()
            # Not another alias, such as `typedef const struct s const_s`.
            if kind(d) in (K.STRUCT_DECL, K.UNION_DECL) and c.spelling == typedefs.get(d.get_usr()):
                add(("struct", records.get(d.get_usr(), "")), c, "typedef")
    # One word on many functions is a build marker, as `generated` in ncurses.
    markers = Counter(v for k, v in docs.items() if k[0] == "function" and " " not in v)
    found = {k: v for k, v in docs.items() if k[0] != "function" or markers[v] < 3}
    # Add the note after filtering so three deprecated functions do not lose it as a build marker.
    for key in sorted(deprecated):
        doc = found.get(key, "")
        if "Deprecated:" in doc or any(line.startswith("Deprecated.") for line in doc.splitlines()):
            continue
        found[key] = f"{doc}\nDeprecated." if doc else "Deprecated."
    return found
