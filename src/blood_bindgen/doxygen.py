"""Turn the text of a C comment, with its Doxygen commands, into Markdown."""

import re
from collections import defaultdict

RULE = re.compile(r"[-=*#~_+/\\ ]{3,}")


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


def comment(opening: re.Match, body: str, aside) -> str:
    before = opening.string[: opening.start()]
    if (len(before) - len(before.rstrip("\\"))) % 2:
        return opening[0] + body + "-->"
    return CUT


def same(opening: re.Match, body: str, aside) -> str:
    return aside(opening[0])


def code(opening: re.Match, body: str, aside) -> str:
    return fenced(body, opening["language"] or "c", aside)


def verbatim(opening: re.Match, body: str, aside) -> str:
    return fenced(body, "", aside)


def pre(opening: re.Match, body: str, aside) -> str:
    body = body.removeprefix("\n").removesuffix("\n")
    return fenced(f"\n{body}\n" if body else "", "", aside)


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


# Quoted attribute values can contain a greater-than sign.
HTML_ATTRIBUTES = r"""(?:[ \t](?:[^<>"'\n]|"[^"\n]*"|'[^'\n]*')*)?"""
# (opening mark, closing mark, what to do). The first row that matches counts. A region that is never closed is text,
# unless `\Z` is in its closing mark. Where the closing mark is "", the opening one is all of the region.
REGIONS = [
    (FENCE, "", same),
    (SPAN, "", same),
    (r"@@|\\\\", "", same),
    # Not `@code: a parameter`, nor the `{@code ...}` of Java.
    (rf"(?<!\{{){AT}code(?![\w:])(?:\{{\.?(?P<language>[\w+-]*)[^}}\n]*\}})?", r"[@\\]endcode\b|\Z", code),
    (
        r"\{@code[ \t]+(?P<jcode>(?:\{[^{}\n`]*\}|[^\s{}`])(?:[ \t]*(?:\{[^{}\n`]*\}|[^\s{}`]))*)[ \t]*\}",
        "",
        lambda m, _, aside: aside(f"`{m['jcode']}`"),
    ),
    (rf"{AT}verbatim\b", r"[@\\]endverbatim\b|\Z", verbatim),
    (r"""<[pP][rR][eE](?=[\s/>])(?:[^>"']|"[^"]*"|'[^']*')*>""", r"</[pP][rR][eE]\s*>", pre),
    # Notes for the authors of the library.
    *(
        (rf"(?i:<{name}{HTML_ATTRIBUTES}>)(?=(?:(?!(?i:</{name}\s*>)).)*<!--)", rf"(?i:</{name}\s*>)", span)
        for name in "tt code c kbd samp".split()
    ),
    (r"<!--", r"-->", comment),
    (rf"{AT}internal\b", r"[@\\]endinternal\b|\Z", cut),
    (rf"{AT}endinternal\b", "", cut),
    (rf"{AT}f\$\s*[@\\]f\$", "", same),
    (rf"{AT}f\$", r"(?<![@\\])[@\\]f\$", span),
    (rf"{AT}f\(\s*[@\\]f\)", "", same),
    (rf"{AT}f\(", r"(?<![@\\])[@\\]f\)", span),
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

# Commands that become their own name as a title, and those that become another.
SAME_TITLE = """details note attention warning important tip caution deprecated since version author authors maintainer
    date copyright invariant bug todo"""
TITLES = {
    "Returns": "return returns result",
    "Note": "remark remarks",
    "Precondition": "pre",
    "Postcondition": "post",
    "Throws": "throw throws raises exception",
    "See also": "see sa seealso",
}
PARAM = r"(?:\s*\[[\w, ]+\]\s*|\s+)(?:\*(?=\w))?(\w+(?:\[\d*\])?(?:,\w+)*|\.\.\.):?\s+(?:-\s+)?(?=\S)"
HEADING = r"\s+\S+\s+(.+?)\s*$"
# (commands, what follows, what to write). Of two rows for a command, the first that matches counts.
ITEMS = [  # each starts a line of its own, also after some text
    ("param tparam", PARAM, r"`\1`: "),
    ("retval", r"\s+(?:#|::)?([^\s:]+):?$", r"Returns `\1`"),
    ("retval", r"\s+(?:#|::)?([^\s:]+):?\s+(?:-\s+(?=\S))?", r"Returns `\1`: "),
    ("li", r"\s+", "- "),
    (TITLES["Returns"], r":?\s+-\s+(?=\S)", "Returns: "),
    *((names, ":?", f"{title}:") for title, names in TITLES.items()),
    *((name, ":?", f"{name.capitalize()}:") for name in SAME_TITLE.split()),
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
    concept cond copybrief copydetails copydoc def defgroup dir directorygraph docbookinclude dontinclude doxyconfig
    else elseif emoji endcond endif endparblock enum example extends field file fileinfo final fn groupgraph headerfile
    hidecallergraph hidecallgraph hidecollaborationgraph hidedirectorygraph hideenumvalues hidegroupgraph
    hideincludedbygraph hideincludegraph hideinheritancegraph hideinitializer hideinlinesource hiderefby hiderefs
    htmlinclude idlexcept if ifnot implements include includedbygraph includedoc includegraph includelineno ingroup
    inheritancegraph interface latexinclude license line lineinfo mainpage maninclude memberof module name namespace
    newpage noop nosubgrouping overload override package page parblock private privatesection property protected
    protectedsection protocol public publicsection pure qualifier raisevalue raisewarning record refitem related
    relatedalso relates relatesalso requirement rtfinclude satisfies sealed showdate showenumvalues showinitializer
    showinlinesource showrefby showrefs skip skipline snippet snippetdoc snippetlineno static struct subpage
    tableofcontents test typedef union until var verbinclude verifies vhdlflow weakgroup xmlinclude xrefitem
    """.split()
)
REF = r"""[@\\]ref\s+((?:::|\#)?\w+(?:(?:::|\#|\.|->)\w+)*(?:\(\))?)(?:[ \t]+"([^"\n]+(?:\n[^"\n]+)?)")?"""
LINK = r"[@\\]link\s+((?:(?![@\\]endlink\b)\S)+)\s+((?:(?![@\\](?:end)?link\b).)*?)[@\\]endlink(?!\w)"


def target(m: re.Match) -> str:
    """The text of a link, or else the name that it links to."""
    return (m[2] or "").strip() or f"`{m[1].lstrip(':#')}`"


EMPHASIS = (
    rf"(?i)<(?P<tag>(?P<bold>b|strong)|i|em)(?(bold){HTML_ATTRIBUTES})>"
    rf"(?P<words>(?:(?!{BLANK}|</?(?P=tag)(?=[ \t>]))[^`{ASIDE}])+)</(?P=tag)>"
)


def emphasis(m: re.Match) -> str:
    mark = "**" if m["bold"] else "*"
    words = m["words"].strip()
    same = r"(?i)<(?:i|em)>" if mark == "*" else rf"(?i)<(?:b|strong){HTML_ATTRIBUTES}>"
    if not words or "*" in words or re.search(same, words):
        return m[0]
    # Check for literal stars before adding any for the inner tags. Each match excludes its own tag inside.
    return f"{mark}{re.sub(EMPHASIS, emphasis, words)}{mark}"


NUMERIC_ENTITY = r"&#(?:[0-9]+|[xX][0-9a-fA-F]+);"


def numeric_entity(m: re.Match, *, angle: bool = False) -> str:
    raw = m[0][2:-1]
    is_hex = raw[0] in "xX"
    digits = (raw[1:] if is_hex else raw).lstrip("0") or "0"
    if len(digits) > 3:
        return m[0]
    code = int(digits, 16 if is_hex else 10)
    if 32 <= code <= 126 and (angle or code not in (60, 62)) and not (angle and code == 96):
        return chr(code)
    return m[0]


def entities(text: str, *, angle: bool = True) -> str:
    named = {"quot": '"', "amp": "&", "mdash": "-", "ndash": "-", **({"lt": "<", "gt": ">"} if angle else {})}
    return re.sub(
        rf"&({'|'.join(named)});|{NUMERIC_ENTITY}",
        lambda m: named[m[1]] if m[1] else numeric_entity(m, angle=angle),
        text,
    )


IMG_ALT = re.compile(r"""(?i)(?:^|[\s/])alt\s*=\s*(?:"([^"\n]*)"|'([^'\n]*)')""")


def html_image(m: re.Match) -> str:
    alt = IMG_ALT.search(m["attrs"] or "")
    text = entities((alt[1] if alt[1] is not None else alt[2]).strip(), angle=False) if alt else ""
    if text:
        return f"{m['pre']}{text}{m['post']}"
    return " " if m["pre"] and m["post"] else ""


# (pattern, what to write), in this order. Code spans, formulas and escapes such as `@@` are already set aside.
INLINE = [
    (
        rf"(?i:<(?P<tag>tt|code|c|kbd|samp){HTML_ATTRIBUTES}>(?:(?!{BLANK}).)*?</(?P=tag)\s*>)"
        r"|[ \t]+[@\\]anchor[ \t]+\w+(?:[.:-]\w+)*(?!\S)",
        lambda m: m[0] if m[1] else "",
    ),
    (r"(?<!\w)[@\\][acp] (\"[^\"\n]*\"|'[^'\n]*'|[-*]?\w+(?:(?:::|\.|->)\w+)*)", r"`\1`"),
    (r"(?<!\w)[@\\]b (\w+(?:-\w+)*)", r"**\1**"),
    (r"(?<!\w)[@\\](?:em|e|i) (\w+(?:-\w+)*)", r"*\1*"),
    (rf"\[([^\[\]]+)\]\({REF}\)", r"\1"),
    (rf"(?<!\w){LINK}", target),
    (rf"(?<!\w){REF}", target),
    (r"\\(--|::|[%#&$\x22.=])", r"\1"),
    # Not around a code span, nor over a blank line.
    (
        rf"(?i:<(?P<tag>tt|code|c|kbd|samp){HTML_ATTRIBUTES}>\s*"
        rf"((?:(?!{BLANK})[^`{ASIDE}])+?)\s*</(?P=tag)>)"
        rf"|(?i:</?(?:center|small|span){HTML_ATTRIBUTES}>)|&(?:quot|amp|mdash|ndash);",
        lambda m: f"`{entities(m[2])}`" if m[2] else "" if m[0][0] == "<" else entities(m[0], angle=False),
    ),
    (
        rf"{SPAN}|(?P<pre>[ \t]*)(?i:<img(?P<attrs>{HTML_ATTRIBUTES})>)(?P<post>[ \t]*)",
        lambda m: html_image(m) if m["attrs"] is not None else m[0],
    ),
    (
        r"\{@link[ \t]+(#?[\w$][\w.#$]*(?:\([^(){}\n]*\))?)(?:[ \t]+([^{}\n]*))?\}|" + SPAN,
        lambda m: target(m) if m[1] else m[0],
    ),
    (EMPHASIS, emphasis),
    (
        rf"(?i)<(?P<tag>del|s|strike)>((?:(?!{BLANK}|</?(?:del|s|strike)>)[^`{ASIDE}])+)</(?P=tag)>",
        lambda m: f"~~{m[2].strip()}~~" if m[2].strip() and "~~" not in m[2] else m[0],
    ),
    (
        rf"""(?i)<a\s+href=(?P<q>["'])(?P<url>[^\s()"'<>`{ASIDE}]+)(?P=q)[^>]*>"""
        rf"""(?P<text>(?:(?!{BLANK}|</a>)[^`{ASIDE}])+?)</a>""",
        lambda m: f"[{m['text'].strip()}]({m['url']})" if m["text"].strip() else m[0],
    ),
    (
        rf"{SPAN}|(?P<link>(?<!\w)\[[^\[\]\n]+\])(?P<url>\([^)\s]+\))|{NUMERIC_ENTITY}",
        lambda m: (
            re.sub(rf"{SPAN}|{NUMERIC_ENTITY}", lambda x: numeric_entity(x) if x[0][0] == "&" else x[0], m["link"])
            + m["url"]
            if m["link"]
            else (numeric_entity(m) if m[0][0] == "&" else m[0])
        ),
    ),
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
    rf"""|(?P<command>(?:\\|(?<!\w)@)n(?!(?:{OTHER_N})\b)|<[bB][rR]\s*/?>)""",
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
    """Doxygen `\\n` and `@n`, and `<br>`, as line breaks."""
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
    if heading := re.fullmatch(r"(\s*)<h([1-6])\b[^>]*>(.*?)</h\2\s*>\s*", line, re.I):
        return heading[1] + "#" * int(heading[2]) + " " + heading[3].strip()
    line = re.sub(r"^([ \t]*)-#[ \t]+", r"\g<1>1. ", line)
    if RULE.fullmatch(line.strip()):
        return ""
    if re.fullmatch(r"\s*[@\\][{}]\s*", line):
        return None
    if m := re.match(r"(\s*)[@\\](\w+)", line):
        # `@name: its name` is a parameter in the comments of Linux and GLib, not a command.
        if m[2] in DROPPED and not re.match(r":[ \t]*\S", line[m.end() :]):
            return None
        for follows, write in STARTS.get(m[2], ()):
            if found := follows.match(line, m.end()):
                return block((m[1] + found.expand(write) + line[found.end() :]).rstrip())
    return line


def html_items(lines: list[str]) -> list[str]:
    """Split HTML list items after code regions have been set aside."""
    out = []
    for line in lines:
        if not re.search(r"</?(?:ul|ol|li)>", line, re.I):
            out.append(line)
            continue
        indent = line[: len(line) - len(line.lstrip())]
        text = re.sub(r"</?(?:ul|ol)>|</li>", "\n", line, flags=re.I)
        text = re.sub(r"<li>[ \t]*", "\n- ", text, flags=re.I)
        out.extend(indent + part.strip() for part in text.splitlines() if part.strip())
    return out


def html_paragraphs(lines: list[str]) -> list[str]:
    """Turn HTML `<p>` into paragraph breaks and drop `</p>` after code regions are set aside."""
    out: list[str] = []
    wanted = False  # a break that waits for the text that follows it
    for line in lines:
        tagged = re.search(r"</?p\b[^>]*>", line, re.I)
        indent = line[: len(line) - len(line.lstrip())]
        parts = re.split(r"<p\b[^>]*>", re.sub(r"</p\s*>", "", line, flags=re.I), flags=re.I) if tagged else [line]
        for i, part in enumerate(parts):
            wanted = wanted or i > 0
            text = indent + part.strip() if tagged else part
            if not text.strip():
                if not tagged:
                    out.append(text)
                continue
            if wanted and out and out[-1].strip():
                out.append("")
            wanted = False
            out.append(text)
    return out


INLINE_TAG = re.compile(
    rf"(?is)<(?P<tag>(?P<code>tt|code|c|kbd|samp)|b|strong|i|em|del|s|strike|a){HTML_ATTRIBUTES}>"
    rf"(?:(?!{BLANK}|(?(code)(?!)|<(?P=tag)(?=[ \t>]))).)*?</(?P=tag)>"
)


def translated_prose(lines: list[str]) -> list[str]:
    """The text between the regions, first line by line and then inline."""
    # A Markdown table starts with a header and a delimiter row. Keep pipes escaped inside its cells.
    if any(r"\|" in line for line in lines):
        lines = lines.copy()
        rows = [(m[0].count(">"), line[m.end() :]) for line in lines if (m := re.match(r"[ \t]*(?:>[ \t]*)*", line))]
        table = None
        for i, (depth, body) in enumerate(rows):
            if not body.strip() or depth != table:
                table = None
            if table is None and "|" in body and i + 1 < len(rows) and rows[i + 1][0] == depth:
                cells = rows[i + 1][1].strip().strip("|").split("|")
                if "|" in rows[i + 1][1] and all(re.fullmatch(r":?-+:?", c.strip()) for c in cells):
                    table = depth
            if table is None:
                lines[i] = lines[i].replace(r"\|", "|")
    text = "\n".join(html_items(html_paragraphs(line_breaks(lines))))
    text = INLINE_TAG.sub(lambda m: m[0].replace("-#", CUT), text)
    found = [block(part) for line in text.split("\n") for part in items(line)]
    text = "\n".join(x for x in found if x is not None).replace(CUT, "-#")
    for pattern, write in INLINE:
        text = re.sub(pattern, write, text, flags=re.S)
    return text.split("\n")
