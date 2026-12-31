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


# How the text of a comment becomes Markdown, in two passes:
#
# 1. By blocks: `regions` finds what goes from one mark to another, such as code, formulas, diagrams and notes. It cuts
#    it, or sets it aside so that nothing below changes it. Then `block` reads the command that begins each line.
# 2. Inline: the commands inside the text that is left.
#
# A new command is a row in REGIONS, ITEMS, LINES, DROPPED or INLINE. A command without a row stays as it is.

# They stand for what was cut, and for what was set aside. `printable` leaves neither in a comment.
CUT, ASIDE = "\x01", "\x00"
# The mark of a command. It is not inside a word, such as an email address, but it may follow a line break (`\\n`).
AT = r"(?:(?<!\w)|(?<=[@\\]n))[@\\]"
BLANK = r"\n[ \t]*\n"
# `word' is quoted, as in Doxygen, and not the start of a code span.
QUOTE = r"`[^`'\n]+'(?=[\s.,;:!?)]|\Z)"
SPAN = rf"(?<!`)(?!{QUOTE})(?P<ticks>`+)(?!`)(?:(?!{BLANK}).)+?(?<!`)(?P=ticks)(?!`)"
FENCE = (
    r"^[ \t]*(?P<fence>`{3,}(?=[^`\n]*$)|~{3,})[^\n]*"
    r"(?:\n(?![ \t]*(?P=fence))[^\n]*)*(?:\n[ \t]*(?P=fence)[^\n]*)?"
)


# What to do with a region. `opening` is the match of its opening mark, and `aside` keeps a text from any other change.
def cut(opening: re.Match, body: str, aside) -> str:
    return f"{CUT}\n{CUT}" if "\n" in body else CUT


def same(opening: re.Match, body: str, aside) -> str:
    return aside(opening[0])


def code(opening: re.Match, body: str, aside) -> str:
    return fenced(body, opening["language"] or "c", aside)


def verbatim(opening: re.Match, body: str, aside) -> str:
    return fenced(body, "", aside)


def fenced(body: str, language: str, aside) -> str:
    first, *lines = body.split("\n")
    if first.strip():
        lines.insert(0, first.strip())
    if lines and (last := lines.pop().rstrip()):
        lines.append(last)
    block = aside("\n".join([f"```{language}", *lines, "```"]))
    return f"{CUT}\n{block}\n{CUT}"


def span(opening: re.Match, body: str, aside) -> str:
    words = re.sub(r"\s*\n\s*", " ", body.strip())
    return aside(f"`{words}`")


# (opening mark, closing mark, what to do). The first row that matches counts. A region that is never closed is text,
# unless `\Z` is in its closing mark. Where the closing mark is "", the opening one is all of the region.
REGIONS = [
    (FENCE, "", same),
    (SPAN, "", same),
    (r"@@|\\\\", "", same),
    # Not `@code: a parameter`, nor the `{@code ...}` of Java.
    (rf"(?<!\{{){AT}code(?![\w:])(?:\{{\.?(?P<language>[\w+-]*)[^}}\n]*\}})?", r"[@\\]endcode\b|\Z", code),
    (rf"{AT}verbatim\b", r"[@\\]endverbatim\b|\Z", verbatim),
    # Notes for the authors of the library.
    (rf"{AT}internal\b", r"[@\\]endinternal\b|\Z", cut),
    (rf"{AT}endinternal\b", "", cut),
    (rf"{AT}f\$\s*[@\\]f\$", "", same),
    (rf"{AT}f\$", r"(?<![@\\])[@\\]f\$", span),
    (rf"{AT}f\[", r"[@\\]f\]", cut),
    (rf"{AT}f\{{[^}}\s]+\}}\{{", r"[@\\]f\}", cut),
    (rf"{AT}startuml\b", r"[@\\]enduml\b", cut),
    (rf"{AT}startdot\b", r"[@\\]enddot\b", cut),
    *(
        (rf"{AT}{name}\b", rf"[@\\]end{name}\b", cut)
        for name in "docbookonly dot htmlonly latexonly manonly mermaid msc rtfonly secreflist xmlonly".split()
    ),
    (r"^[ \t]*[@\\](?:image|(?:dia|dot|mermaid|msc|plantuml)file)\b(?!:[ \t]*\S)[^\n]*", "", cut),
]
OPENING = re.compile("|".join(f"(?P<row{i}>{opening})" for i, (opening, _, _) in enumerate(REGIONS)), re.S | re.M)
# What does not close a region: an example inside one that is cut, and what follows the paragraph of a code span.
SKIPPED = {
    cut: rf"{AT}(?P<example>code|verbatim)(?!\w).*?[@\\]end(?P=example)\b|(?<!`)(`+)(?!`)[^\n]+?(?<!`)\2(?!`)",
    span: rf"{BLANK}.*",
}

TITLES = {
    "Returns": "return returns result",
    "Details": "details",
    "Note": "note remark remarks",
    "Attention": "attention",
    "Warning": "warning",
    "Important": "important",
    "Tip": "tip",
    "Caution": "caution",
    "Deprecated": "deprecated",
    "Since": "since",
    "Version": "version",
    "Author": "author",
    "Authors": "authors",
    "Maintainer": "maintainer",
    "Date": "date",
    "Copyright": "copyright",
    "Invariant": "invariant",
    "Precondition": "pre",
    "Postcondition": "post",
    "Throws": "throw throws raises exception",
    "Bug": "bug",
    "Todo": "todo",
    "See also": "see sa seealso",
}
PARAM = r"(?:\s*\[[\w, ]+\])?\s+(\w+(?:,\w+)*|\.\.\.)\s+(?=\S)"
HEADING = r"\s+\S+\s+(.+?)\s*$"
# (commands, what follows, what to write). Of two rows for a command, the first that matches counts.
ITEMS = [  # each starts a line of its own, also after some text
    ("param tparam", PARAM, r"`\1`: "),
    ("retval", r"\s+(?:#|::)?([^\s:]+):?$", r"Returns `\1`"),
    ("retval", r"\s+(?:#|::)?([^\s:]+):?\s+", r"Returns `\1`: "),
    ("li", r"\s+", "- "),
    *((names, ":?", f"{title}:") for title, names in TITLES.items()),
]
LINES = [  # only at the start of a line
    ("arg", PARAM, r"`\1`: "),
    ("brief short", r"\s+|$", ""),
    ("par", r"\s+(.+?)\s*$", r"**\1**"),
    ("par", r"$", ""),
    ("section", HEADING, r"## \1"),
    ("subsection", HEADING, r"### \1"),
    ("subsubsection", HEADING, r"#### \1"),
    ("subsubsubsection", HEADING, r"##### \1"),
    ("paragraph subparagraph subsubparagraph", HEADING, r"###### \1"),
]
# The whole line goes: it says nothing to who calls the function.
DROPPED = set(
    """
    abstract addindex addtogroup anchor bibliography callergraph callgraph category cite class collaborationgraph
    concept cond copybrief copydetails copydoc def defgroup dir directorygraph docbookinclude dontinclude else elseif
    emoji endcond endif endparblock enum example extends field file fileinfo final fn groupgraph headerfile
    hidecallergraph hidecallgraph hidecollaborationgraph hidedirectorygraph hideenumvalues hidegroupgraph
    hideincludedbygraph hideincludegraph hideinheritancegraph hideinitializer hideinlinesource hiderefby hiderefs
    htmlinclude idlexcept if ifnot implements include includedbygraph includedoc includegraph includelineno ingroup
    inheritancegraph interface latexinclude license line lineinfo mainpage maninclude memberof module name namespace
    newpage noop nosubgrouping overload override package page parblock private privatesection property protected
    protectedsection protocol public publicsection pure qualifier raisevalue record refitem related relatedalso relates
    relatesalso requirement rtfinclude satisfies sealed showdate showenumvalues showinitializer showinlinesource
    showrefby showrefs skip skipline snippet snippetdoc snippetlineno static struct subpage tableofcontents test typedef
    union until var verbinclude verifies vhdlflow weakgroup xmlinclude xrefitem
    """.split()
)
REF = r"""[@\\]ref\s+((?:::|\#)?\w+(?:(?:::|\#|\.|->)\w+)*(?:\(\))?)(?:[ \t]+"([^"\n]+(?:\n[^"\n]+)?)")?"""
LINK = r"[@\\]link\s+((?:(?![@\\]endlink\b)\S)+)\s+((?:(?![@\\](?:end)?link\b).)*?)[@\\]endlink(?!\w)"


def target(m: re.Match) -> str:
    """The text of a link, or else the name that it links to."""
    return (m[2] or "").strip() or f"`{m[1].lstrip(':#')}`"


# (pattern, what to write), in this order. Code spans, formulas and escapes such as `@@` are already set aside.
INLINE = [
    (r"(?<!\w)[@\\][acp] (\"[^\"\n]*\"|'[^'\n]*'|\*?\w+(?:(?:\.|->)\w+)*)", r"`\1`"),
    (r"(?<!\w)[@\\]b (\w+(?:-\w+)*)", r"**\1**"),
    (r"(?<!\w)[@\\](?:em|e|i) (\w+(?:-\w+)*)", r"*\1*"),
    (rf"\[([^\[\]]+)\]\({REF}\)", r"\1"),
    (rf"(?<!\w){LINK}", target),
    (rf"(?<!\w){REF}", target),
    (r"<(?P<tag>tt|code|c)>(.*?)</(?P=tag)>", r"`\2`"),
]


def by_command(rows) -> dict[str, list]:
    found = defaultdict(list)
    for commands, follows, write in rows:
        for command in commands.split():
            found[command].append((re.compile(follows), write))
    return dict(found)


STARTS = by_command(ITEMS + LINES)
ITEM = re.compile(rf"\s+(?=[@\\]({'|'.join(by_command(ITEMS))})\b)")
# `\n` and `@n` are line breaks, but not where they begin another command, such as `\note`.
OTHER_N = "|".join(x[1:] for x in sorted([*DROPPED, *STARTS, "noexcept", "noreturn", "nullptr"]) if x[0] == "n")
LINE_BREAK = re.compile(
    # Nor in quotes: `"\n"` and `'\n'` are C literals. The `'` of `don't` and an escaped `\"` quote nothing.
    rf"""\\(?!n).|"(?:\\.|(?!{BLANK})[^"\\])*"|(?<![^\W_])'(?:\\.|(?!{BLANK})[^'\\])*'|{QUOTE}"""
    rf"""|(?P<command>(?:\\|(?<!\w)@)n(?!(?:{OTHER_N})\b))""",
    re.S,
)


def printable(line: str) -> str:
    """A control character or a Unicode line break must not end the `///` line."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]", " ", line).rstrip()


def clean(lines: list[str]) -> str:
    # One space after the marker is not indentation.
    if all(x.startswith(" ") for x in lines if x.strip()):
        lines = [x[1:] for x in lines]
    doc = "\n".join(translated([printable(x) for x in lines])).strip("\n").rstrip()
    # `/* 3 */` only repeats the value, `J M D` needs the legend of its table, and `IMP: R-1-2` is sqlite's index.
    return "" if re.fullmatch(r"\d+|([A-Z] +)*[A-Z]|IMP: R-\d+-\d+", doc) else doc


def translated(lines: list[str]) -> list[str]:
    """The lines of a comment, with the Doxygen commands that we know in Markdown."""
    text, literals = regions(lines)
    text = "\n".join(translated_prose(text.split("\n")))
    return restored(re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", text), literals)


def without_diagrams(lines: list[str]) -> list[str]:
    """The lines without the regions that are cut, and nothing else translated but code and formulas."""
    return restored(*regions(lines))


def restored(text: str, literals: list[str]) -> list[str]:
    text = re.sub(rf"{ASIDE}(\d+){ASIDE}", lambda m: literals[int(m[1])], text)
    return text.split("\n") if text else []


def regions(lines: list[str]) -> tuple[str, list[str]]:
    """The text without its regions, and those that were set aside."""
    text, out, literals, at = "\n".join(lines), [], [], 0

    def aside(literal: str) -> str:
        literals.append(literal)
        return f"{ASIDE}{len(literals) - 1}{ASIDE}"

    while opening := OPENING.search(text, at):
        out.append(text[at : opening.start()])
        at = opening.end()
        _, closing, action = REGIONS[int(opening.lastgroup.removeprefix("row"))]
        skipped = f"{SKIPPED[action]}|" if closing and action in SKIPPED else ""
        marks = re.compile(f"{skipped}(?P<end>{closing})", re.S).finditer(text, at)
        if end := next((m for m in marks if m["end"] is not None), None):
            out.append(action(opening, text[at : end.start()], aside))
            at = end.end()
        else:
            out.append(opening[0])
    text = "".join(out) + text[at:]
    # A line of which nothing is left goes too. Of the spaces on both sides of a cut, one side is enough.
    text = re.sub(rf"\s*{CUT}[\s{CUT}]*\Z", "", text)
    text = re.sub(rf"^[ \t]*{CUT}[ \t{CUT}]*\n", "", text, flags=re.M)
    text = re.sub(rf"^([ \t]*){CUT}[ \t{CUT}]*", r"\1", text, flags=re.M)
    return re.sub(rf"[ \t]*{CUT}(?=[\s.,;:!?]|\Z)|{CUT}", "", text), literals


def line_breaks(lines: list[str]) -> list[str]:
    """Doxygen `\\n` and `@n` as line breaks."""
    out = []
    for line in LINE_BREAK.sub(lambda m: CUT if m["command"] else m[0], "\n".join(lines)).split("\n"):
        # The break replaces the spaces around it; the new line keeps the indent of the old.
        indent = line[: len(line) - len(line.lstrip())]
        first, *rest = line.split(CUT)
        parts = [first.rstrip() if rest else first, *(indent + x.strip() if x.strip() else "" for x in rest)]
        # A break at either end is the break to the next line, which the lines already have:
        # `First.\n` above `Second.` is two lines, not three. `\n\n` still leaves a blank one.
        if rest and not parts[0].strip():
            parts.pop(0)
        if rest and parts and not parts[-1].strip():
            parts.pop()
        out += parts
    return out


def items(line: str) -> list[str]:
    """A command such as `@param` after some text starts a line of its own."""
    indent = line[: len(line) - len(line.lstrip())]
    parts, start = [], 0
    for m in ITEM.finditer(line):
        before = line[: m.start()]
        if not re.search(r"[A-Za-z0-9]", before):
            # A bullet alone before the command, as in `* @param s ...`: the bullet goes.
            if before.strip() in ("*", "-"):
                start = m.end()
            continue
        # `if @return == 0` talks about the value, not a Returns line.
        if m[1] in ("return", "returns", "result") and not (
            before.endswith((".", "!", "?", ";")) or re.search(r"[@\\]t?param\b", before)
        ):
            continue
        parts.append(line[start : m.start()])
        start = m.end()
    parts.append(line[start:])
    return [parts[0], *(indent + part for part in parts[1:])]


def block(line: str) -> str | None:
    """A line with the command that begins it in Markdown, or None if the line goes."""
    if RULE.fullmatch(line.strip()):
        return ""
    if m := re.match(r"(\s*)[@\\](\w+)", line):
        # `@name: its name` is a parameter in the comments of Linux and GLib, not a command.
        if m[2] in DROPPED and not re.match(r":[ \t]*\S", line[m.end() :]):
            return None
        for follows, write in STARTS.get(m[2], ()):
            if found := follows.match(line, m.end()):
                return block((m[1] + found.expand(write) + line[found.end() :]).rstrip())
    return line


def translated_prose(lines: list[str]) -> list[str]:
    """The text between the regions, first line by line and then inline."""
    found = [block(part) for line in line_breaks(lines) for part in items(line)]
    text = "\n".join(x for x in found if x is not None)
    for pattern, write in INLINE:
        text = re.sub(pattern, write, text, flags=re.S)
    return text.split("\n")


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
