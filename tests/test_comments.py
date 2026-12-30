"""Comments that must go to the right declaration, or to none."""

import pytest
from clang import cindex

from blood_bindgen import comments


def is_record(c):
    return comments.kind(c) in (cindex.CursorKind.STRUCT_DECL, cindex.CursorKind.UNION_DECL)


def docs(tmp_path, source, **others):
    for name, text in {"case.h": source, **others}.items():
        (tmp_path / name).write_bytes(text if isinstance(text, bytes) else text.encode())
    options = cindex.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD
    tu = cindex.Index.create().parse(str(tmp_path / "case.h"), ["-std=c2x"], options=options)
    typedefs = {
        c.underlying_typedef_type.get_canonical().get_declaration().get_usr(): c.spelling
        for c in tu.cursor.get_children()
        if c.kind == cindex.CursorKind.TYPEDEF_DECL and not c.underlying_typedef_type.is_const_qualified()
    }
    names = {c.spelling for c in tu.cursor.walk_preorder()}
    records = {c.get_usr(): typedefs.get(c.get_usr(), c.spelling) for c in tu.cursor.walk_preorder() if is_record(c)}
    found = comments.collect(tu, typedefs, {}, names, records)
    return {key[1:] if key[0] == "field" else key[1]: doc for key, doc in found.items()}


CASES = {
    "crlf_string": ('#define S "\\\r\n// fake"\r\nvoid f(void);\r\n', {}),
    "digit_separator": ("#define N 1'000 // don't break\n", {"N": "don't break"}),
    "latin_1": (b"/* Tama\xf1o */\n#define N 64\n", {"N": "Tama\u00f1o"}),
    "not_latin_1": (b"/* \xc4\xe3\xba\xc3 */\n#define N 64\n", {}),
    "crlf_line_comment": ("// hello \\\r\nworld\r\nvoid f(void);\r\n", {"f": "hello  world"}),
    "form_feed": ("/* a\x0cb\u2028c */\nvoid f(void);\n", {"f": "a b c"}),
    "empty_block": ("/**/\nvoid f(void);\n/***/\nvoid g(void);\n", {}),
    "block_before_line_comment": (
        "/* Adds two integers. */ // NOLINT\nint add(int a, int b);\n",
        {"add": "Adds two integers."},
    ),
    "multiline_block_before_line_comment": (
        "/* Adds two integers.\n * Returns their sum.\n */ // NOLINT\nint add(int a, int b);\n",
        {"add": "Adds two integers.\nReturns their sum."},
    ),
    "two_fields": (
        "struct s {\n int x, /* of x */\n  y; /* of y */\n};\n",
        {("s", "x"): "of x", ("s", "y"): "of y"},
    ),
    "fields_on_a_line": (
        "struct s {\n int x, /* of x */ y, /* of y */ z; /* of z */ // NOLINT\n};",
        {("s", "x"): "of x", ("s", "y"): "of y", ("s", "z"): "of z"},
    ),
    "union_typedef": ("typedef union { int i; float f; } u; /* A number. */\n", {"u": "A number."}),
    "both_fields": ("struct s {\n int x, y; /* size */\n};\n", {("s", "x"): "size", ("s", "y"): "size"}),
    "brace_before_comma": (
        "#define END }\nenum e {\n A = 1 END;\nenum f {\n B = 2, // of B\n};\n",
        {"B": "of B"},
    ),
    "one_line_enum": ("/* The actions. A, B. */\nenum e { A, B, C };\n\nint x;\n", {}),
    "comment_before_enum_closer": (
        "enum one { A1, /**< first */ B1 /**< second */ }; /* A choice. */\n",
        {"A1": "first", "B1": "second"},
    ),
    "enumerators_on_a_line": ("enum e {\n /* The first two */\n A, B,\n\n C\n};\n", {}),
    "macro_fields": (
        "#define COMMON int a; int b\nstruct s {\n /* shared */\n COMMON;\n};\n",
        {},
    ),
    "macro_enumerator": ("#define O(n) n\nenum e {\n /* of X */\n O(X),\n};\n", {"X": "of X"}),
    "continued_define": ("#define FOO 1 \\\n    /* of FOO */\n#define BAR 2\n", {}),
    "after_a_directive": ("#define A 1\n/* of f */\nvoid f(void);\n", {"f": "of f"}),
    "stars": ("/*\n * One.\n *   Two.\n */\nvoid f(void);\n", {"f": "One.\n  Two."}),
    "trailing_on_its_own_line": ("struct s {\n int a;\n /**< of a */\n int b;\n};\n", {}),
    "tab_column": (
        "struct s {\nint a;\t// of a\n        // more of a\n int b;\n};\n",
        {("s", "a"): "of a\nmore of a"},
    ),
    "region_macro": ("/* The API */\nMY_BEGIN_DECLS\nint f(void);\n", {}),
    "code_after_block": ("int x(void); /* start\n end */ int y(void);\n", {}),
    "banner_below": ("void f(void);\n/* ===== Math =====\n */\n\nvoid g(void);\n", {}),
    "one_line_below": ("void f(void);\n/* No g yet. */\n\n", {}),
    "indented_below": ("void f(void);\n   /* Reads it. */\n\n", {"f": "Reads it."}),
    "below_at_the_end": ("void f(void);\n   /* Reads it. */", {"f": "Reads it."}),
    "const_alias": ("struct s { int x; };\n/* Read-only */\ntypedef const struct s cs;\n", {}),
    "licence": ("/* Copyright (c) 2020 Someone */\nint f(void);\n", {}),
    "list_of_flags": ("/* Flags: ONE, TWO */\n#define ONE 1\n#define TWO 2\n", {}),
    "table_row": ("#define A 1 /* Table Name      NULL */\n", {}),
    "letters": ("#define A 1 /* J M D */\n", {}),
    "open_bracket": ("#define A 1 /* ) Keep them */\n", {}),
    "commented_out": ("#define A 1\n/* #undef B */\n#define C 2\n\n// int old(void);\nint f(void);\n", {}),
    "function_count": (
        "/* Count of registered functions. */\nint count_functions(void);\n",
        {"count_functions": "Count of registered functions."},
    ),
    "routine_number": ("/* Number of routines */\nint size(void);\n", {"size": "Number of routines"}),
    "group_title": ("/* Long double versions of above functions. */\nvoid f(void);\n", {}),
    "list_heading": (
        "/* Painting functions */\nvoid paint(void);\n\n// The following were added in 7.2\n#define A 1\n",
        {},
    ),
    "long_trailing_in_a_run": (
        "/* Release flags */\n#define A 1 /* Not with\n B */\n#define B 2\n",
        {"A": "Not with\nB"},
    ),
    "these_fields": (
        "struct s {\n /* The map is in these fields. */\n int n; /* in use */\n int map;\n};\n",
        {("s", "n"): "in use"},
    ),
    "also": ("/* Also set the level. */\nvoid f(void);\n\nvoid g(void);\n", {}),
    "added_in": ("/* This was added in version 7.19.1 */\n#define A B\n", {}),
    "requirement_tag": ("#define A 1 /* IMP: R-37514-35566 */\n", {}),
    "invalid_row": ("#define A 1 /* (INVALID)     warn data */\n", {}),
    "divider": ("/* The ones above are old. Those below are new.\n */\nvoid f(void);\n", {}),
    "plural_structs": ("/* Data structures for drawing. */\nstruct s { int x; };\n", {}),
    "doxygen_bold_italic": (
        "/** Returns \\b true if \\em valid, @e ready, or @b false. */\nint is_valid(void);\n",
        {"is_valid": "Returns **true** if *valid*, *ready*, or **false**."},
    ),
    "doxygen_i_italic": (
        "/** Use @i italic and \\i here, not user@i.example or `keep @i literal`. */\nint f(void);\n",
        {"f": "Use *italic* and *here*, not user@i.example or `keep @i literal`."},
    ),
    "doxygen_p_c_a_non_word": (
        "/** Pass @p *size bytes, open with \\c \"rb\" or @c 'x'. */\nint open_stream(int *size);\n",
        {"open_stream": "Pass `*size` bytes, open with `\"rb\"` or `'x'`."},
    ),
    "doxygen_member_access": (
        "/** Access @p ctx->fd or @p cfg.flags. See \\c a->b.c, then @c x. */\nint read_fd(void *ctx);\n",
        {"read_fd": "Access `ctx->fd` or `cfg.flags`. See `a->b.c`, then `x`."},
    ),
    "doxygen_list_items": (
        "/** Supported modes:\n * @li read mode\n * \\li write mode\n */\nint set_mode(int mode);\n",
        {"set_mode": "Supported modes:\n- read mode\n- write mode"},
    ),
    "doxygen_par_headings": (
        "/** Opens a device.\n * @par Thread safety:\n * Safe to call from any thread.\n"
        " * \\par Example\n * Call once at startup.\n * @par\n * Done.\n */\nint open_device(void);\n",
        {
            "open_device": "Opens a device.\n**Thread safety:**\nSafe to call from any thread.\n"
            "**Example**\nCall once at startup.\n\nDone."
        },
    ),
    "midline_deprecated": (
        "/** Divides. \\deprecated use div2 */\nint f(int a);\n",
        {"f": "Divides.\nDeprecated: use div2"},
    ),
    "midline_param_and_return": (
        "/** Adds. \\param a the number \\return the sum */\nint g(int a);\n",
        {"g": "Adds.\n`a`: the number\nReturns: the sum"},
    ),
    "midline_since": (
        "/* Reads it. @since 0.9.15 */\nint f(void);\n",
        {"f": "Reads it.\nSince: 0.9.15"},
    ),
    "extra_titled_tags": (
        "/** Connects to the server.\n * @details More information.\n * @remark Keep it open.\n"
        " * @remarks Both forms appear.\n * @attention Do not free.\n * @result Zero on success.\n */\n"
        "int connect(void);\n",
        {
            "connect": "Connects to the server.\nDetails: More information.\nNote: Keep it open.\n"
            "Note: Both forms appear.\nAttention: Do not free.\nReturns: Zero on success."
        },
    ),
    "midline_extra_titled_tags": (
        "/** Connects. @details More info. \\remark Keep open. @attention Care. @result Zero. */\nint connect(void);\n",
        {"connect": "Connects.\nDetails: More info.\nNote: Keep open.\nAttention: Care.\nReturns: Zero."},
    ),
    "contract_tags": (
        "/** Opens a stream.\n * @pre path != NULL\n * @post returns a valid handle or NULL\n"
        " * @throws EINVAL on invalid path\n * @exception ENOMEM when out of memory\n"
        " * @bug Fails on empty input.\n * @todo Support UTF-16.\n */\nint open_stream(const char *path);\n",
        {
            "open_stream": "Opens a stream.\nPrecondition: path != NULL\n"
            "Postcondition: returns a valid handle or NULL\nThrows: EINVAL on invalid path\n"
            "Throws: ENOMEM when out of memory\nBug: Fails on empty input.\nTodo: Support UTF-16."
        },
    ),
    "midline_contract_tags": (
        "/** Opens it. \\pre a > 0 @post b > 0 \\throws EIO @bug Slow. @todo Cache. */\nint f(int a);\n",
        {"f": "Opens it.\nPrecondition: a > 0\nPostcondition: b > 0\nThrows: EIO\nBug: Slow.\nTodo: Cache."},
    ),
    "metadata_and_invariant_tags": (
        "/** Runs the engine.\n * @version 2.0\n * \\author Alice\n * @date 2026-01-01\n"
        " * \\copyright MIT\n * @invariant x > 0\n */\nint run(int x);\n",
        {"run": "Runs the engine.\nVersion: 2.0\nAuthor: Alice\nDate: 2026-01-01\nCopyright: MIT\nInvariant: x > 0"},
    ),
    "midline_metadata_and_email_preservation": (
        "/** Checks version, author, date, copyright, invariant; mail foo@author.org."
        " \\version 2.0 @author Bob \\date 2026-01-01 @copyright MIT \\invariant x > 0 */\nint check_meta(int x);\n",
        {
            "check_meta": "Checks version, author, date, copyright, invariant; mail foo@author.org.\n"
            "Version: 2.0\nAuthor: Bob\nDate: 2026-01-01\nCopyright: MIT\nInvariant: x > 0"
        },
    ),
    "return_inside_a_sentence": (
        "/** Checks it. if @return == 0, it is not conformant. */\nint f(void);\n",
        {"f": "Checks it. if @return == 0, it is not conformant."},
    ),
    "param_direction_after_a_space": (
        "/** Decodes. @param [in] a the length\n * @param [in, out] b the state\n * @param[out] c the result */\n"
        "int f(int a, int b, int c);\n",
        {"f": "Decodes.\n`a`: the length\n`b`: the state\n`c`: the result"},
    ),
    "param_list_and_variadic": (
        "/** @param[out] x,y coordinates\n * @param ... extra arguments */\nint draw(int *x, int *y, ...);\n",
        {"draw": "`x,y`: coordinates\n`...`: extra arguments"},
    ),
    "param_after_a_bullet": (
        "/* * @param s parser context. */\nint f(int s);\n",
        {"f": "`s`: parser context."},
    ),
    "at_inside_a_word": (
        "/* Write to a@note.example for help. */\nint f(void);\n",
        {"f": "Write to a@note.example for help."},
    ),
    "markers": (
        "".join(f"int f{i}(void); // generated\n" for i in range(3)) + "int g(void); // slow\n",
        {"g": "slow"},
    ),
    "deprecated_marker": (
        "".join(f"void old{i}(void) __attribute__((deprecated));\n" for i in range(3)),
        {f"old{i}": "Deprecated." for i in range(3)},
    ),
    "deprecated_no_comment": (
        '__attribute__((deprecated("use draw"))) int old_draw(int a);\n',
        {"old_draw": "Deprecated."},
    ),
    "deprecated_with_comment": (
        "/* Old. */\nvoid old(void) __attribute__((deprecated));\n",
        {"old": "Old.\nDeprecated."},
    ),
    "deprecated_redeclared": (
        "/** Draw a line. */\nvoid old(void);\nvoid old(void) __attribute__((deprecated));\n",
        {"old": "Draw a line.\nDeprecated."},
    ),
    "deprecated_plain_note": (
        "/* Deprecated. */\nvoid old(void) __attribute__((deprecated));\n",
        {"old": "Deprecated."},
    ),
    "deprecated_with_replacement": (
        "/* Deprecated. Use draw2 instead. */\nvoid old(void) __attribute__((deprecated));\n",
        {"old": "Deprecated. Use draw2 instead."},
    ),
    "deprecated_inline_label": (
        "/* Draw a line. Deprecated: use draw2 instead. */\nvoid old(void) __attribute__((deprecated));\n",
        {"old": "Draw a line. Deprecated: use draw2 instead."},
    ),
    "deprecated_with_note": (
        "/** Draws. @deprecated use new. */\nvoid old(void) __attribute__((deprecated));\n",
        {"old": "Draws.\nDeprecated: use new."},
    ),
    "deprecated_struct_and_constants": (
        "/* An old one. */\nstruct __attribute__((deprecated)) old {\n int a;\n"
        " int b __attribute__((deprecated)); /* of b */\n};\n"
        "enum { OLD_LIMIT __attribute__((deprecated)) = 3, LIMIT };\nenum __attribute__((deprecated)) all { ONE };\n",
        {
            "old": "An old one.\nDeprecated.",
            ("old", "b"): "of b\nDeprecated.",
            "OLD_LIMIT": "Deprecated.",
            "ONE": "Deprecated.",
        },
    ),
    "deprecated_typedef": ("typedef struct s { int a; } s __attribute__((deprecated));\n", {"s": "Deprecated."}),
    "retval": (
        "/** Opens it.\n * @retval 0 It worked.\n * \\retval #OPUS_OK Success\n * @retval -1: No file.\n"
        " * @retval NULL\n */\nint f(void);\n",
        {"f": "Opens it.\nReturns `0`: It worked.\nReturns `OPUS_OK`: Success\nReturns `-1`: No file.\nReturns `NULL`"},
    ),
    "midline_retval": (
        "/** Opens it. @retval 0 It worked. @retval 1 It did not. */\nint f(void);\n",
        {"f": "Opens it.\nReturns `0`: It worked.\nReturns `1`: It did not."},
    ),
    "code": (
        "/** Adds.\n * @code\n"
        " *   add(1,\n *\n *\n *   2); // @param a \\ref b\n *   ----\n * @endcode\n * @see sub\n */\n"
        "int add(int a);\n",
        {"add": "Adds.\n```c\n  add(1,\n\n\n  2); // @param a \\ref b\n  ----\n```\nSee also: sub"},
    ),
    "code_on_a_line": (
        "/** Such as \\code{.cpp} f(); \\endcode or g. */\nint f(void);\n",
        {"f": "Such as\n```cpp\nf();\n```\nor g."},
    ),
    "code_without_end": (
        "/** Adds.\n * @code\n * add(1);\n */\nint add(int a);\n",
        {"add": "Adds.\n```c\nadd(1);\n```"},
    ),
    "verbatim": (
        "/** Example layout:\n * @verbatim\n * [header][payload]\n"
        " *   @param length \\ref packet\n * @endcode\n * @endverbatim\n * @see parse\n */\n"
        "int parse_packet(void);\n",
        {
            "parse_packet": "Example layout:\n```\n[header][payload]\n"
            "  @param length \\ref packet\n@endcode\n```\nSee also: parse"
        },
    ),
    "verbatim_on_a_line": (
        "/** Layout \\verbatim @b bytes \\endverbatim after \\c data. */\nint f(void);\n",
        {"f": "Layout\n```\n@b bytes\n```\nafter `data`."},
    ),
    "verbatim_without_end": (
        "/** Layout:\n * @verbatim\n * @b raw\n */\nint f(void);\n",
        {"f": "Layout:\n```\n@b raw\n```"},
    ),
    "verbatim_marker_in_code": (
        "/** Example.\n * @code{.cpp}\n * @verbatim raw @endverbatim\n * @endcode\n */\nint f(void);\n",
        {"f": "Example.\n```cpp\n@verbatim raw @endverbatim\n```"},
    ),
    "ref": (
        '/** Same as @ref draw, see \\ref drawing_guide "the guide" '
        "or @ref ns::other(). Not a@ref b. */\nint f(void);\n",
        {"f": "Same as `draw`, see the guide or `ns::other()`. Not a@ref b."},
    ),
    "ref_in_a_link": (
        "/** Needs a [current\n * context](@ref context_current), see @ref draw.\n */\nint f(void);\n",
        {"f": "Needs a current\ncontext, see `draw`."},
    ),
    "doxygen_link": (
        "/** See @link foo() the foo function @endlink or \\link bar \\endlink, "
        "also @link #BAZ @endlink and a@link x y @endlink.\n */\nint run(void);\n",
        {"run": "See the foo function or `bar`, also `BAZ` and a@link x y @endlink."},
    ),
    "doxygen_link_multiline": (
        "/** See @link ns::foo() the foo\n * function @endlink.\n */\nint run(void);\n",
        {"run": "See the foo\nfunction."},
    ),
    "ingroup": (
        "/** Opens a window.\n *\n * @ingroup window\n */\nvoid f(void);\n/** \\ingroup window */\nvoid g(void);\n"
        "/** @ingroup window\n *\n * Closes it. */\nvoid h(void);\n",
        {"f": "Opens a window.", "h": "Closes it."},
    ),
    "doxygen_line_break": (
        "/** First sentence.\\nSecond sentence. */\nint f(void);\n",
        {"f": "First sentence.\nSecond sentence."},
    ),
    "doxygen_line_break_quoted": (
        "/** Use \"\\n\" or '\\n' for a newline.\\nNext line. */\nint f(void);\n",
        {"f": "Use \"\\n\" or '\\n' for a newline.\nNext line."},
    ),
    "doxygen_line_break_in_code": (
        '/** First.\\nSecond.\n * @code\n * puts("\\n"); \\n\n * @endcode\n */\nint f(void);\n',
        {"f": 'First.\nSecond.\n```c\nputs("\\n"); \\n\n```'},
    ),
    "doxygen_line_break_paragraph": (
        "/** First. \\n\\n Second. \\note Care. */\nint f(void);\n",
        {"f": "First.\n\nSecond.\nNote: Care."},
    ),
    "doxygen_line_break_apostrophe": ("/** Don't stop.\\nGo. */\nint f(void);\n", {"f": "Don't stop.\nGo."}),
    "doxygen_line_break_at_line_end": (
        "/** First.\\n\n * Second. */\nint f(void);\n",
        {"f": "First.\nSecond."},
    ),
    "doxygen_at_n_line_break": (
        "/** First sentence.@nSecond sentence. */\nint f(void);\n",
        {"f": "First sentence.\nSecond sentence."},
    ),
    "doxygen_at_n_preserves_commands_email_and_quotes": (
        "/** Contact foo@net.org.@nKeep \"@n\" and '@n'. @note Care. */\nint f(void);\n",
        {"f": "Contact foo@net.org.\nKeep \"@n\" and '@n'.\nNote: Care."},
    ),
    "doxygen_cond_and_parblock_markers_dropped": (
        "/** Summary.\n * @cond INTERNAL\n * \\parblock\n"
        " * Details.\n * @endparblock\n * \\endcond\n */\nint f(void);\n",
        {"f": "Summary.\nDetails."},
    ),
    "doxygen_relates_memberof_overload_markers_dropped": (
        "/** Summary.\n * @relates Foo\n * \\memberof Foo\n * @overload\n"
        " * \\overload void f(int)\n * Details.\n */\nint f(void);\n"
        "/** @code\n * @relates Foo\n * @endcode\n */\nint g(void);\n",
        {"f": "Summary.\nDetails.", "g": "```c\n@relates Foo\n```"},
    ),
    "doxygen_copydoc_cite_example_markers_dropped": (
        "/** Summary.\n * @copydoc foo\n * \\copydoc bar()\n * @cite knuth1997\n"
        " * \\cite ref\n * @example ex.c\n * \\example demo/main.c\n * Docs.\n */\nint f(void);\n"
        "/** @code\n * @copydoc foo\n * @endcode\n */\nint g(void);\n"
        "/** See @cite knuth1997 for the proof. */\nint h(void);\n",
        {
            "f": "Summary.\nDocs.",
            "g": "```c\n@copydoc foo\n```",
            "h": "See @cite knuth1997 for the proof.",
        },
    ),
}


@pytest.mark.parametrize("source, expected", CASES.values(), ids=CASES)
def test_comment(source, expected, tmp_path):
    if b"MY_BEGIN" in (source if isinstance(source, bytes) else source.encode()):
        source = "#define MY_BEGIN_DECLS\n" + source
    assert docs(tmp_path, source) == expected


@pytest.mark.parametrize("prefix", ["@", "\\"])
@pytest.mark.parametrize("tag", ["i", "e", "em"])
@pytest.mark.parametrize(
    "source, expected",
    [
        ("Use TAG italic and TAG hyphen-ated.", "Use *italic* and *hyphen-ated*."),
        ("TAG italic", "*italic*"),
        ("Contact userTAG.example or wordTAG untouched.", "Contact userTAG.example or wordTAG untouched."),
        ("TAGfoo stays plain, as does bare TAG.", "TAGfoo stays plain, as does bare TAG."),
        ("`TAG literal` then TAG italic.", "`TAG literal` then *italic*."),
        ("`keep TAG literal` then TAG italic.", "`keep TAG literal` then *italic*."),
        ("``keep ` TAG literal`` then TAG italic.", "``keep ` TAG literal`` then *italic*."),
        ("``keep TAG literal ` here`` then TAG italic.", "``keep TAG literal ` here`` then *italic*."),
        ("`keep\nTAG literal` then TAG italic.", "`keep\nTAG literal` then *italic*."),
        ("Unmatched ` then TAG italic.", "Unmatched ` then *italic*."),
    ],
)
def test_translated_italic(prefix, tag, source, expected):
    command = prefix + tag
    lines = source.replace("TAG", command).split("\n")
    expected_lines = expected.replace("TAG", command).split("\n")
    assert comments.translated(lines) == expected_lines


def test_the_last_define_wins(tmp_path):
    source = '#include "inc.h"\n#undef N\n#define N 2\n'
    assert docs(tmp_path, source, **{"inc.h": "#define N 1 /* internal */\n"}) == {}


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["Public docs.", "@internal", "secret", "@endinternal"], ["Public docs."]),
        (["Public docs.", r"\internal", "secret", r"\endinternal", "More."], ["Public docs.", "More."]),
        (["Public. @internal secret", "secret @endinternal More."], ["Public.", "More."]),
        (["Before @internal secret @endinternal after."], ["Before after."]),
        (["Public docs.", "@internal", "@param x secret"], ["Public docs."]),  # it ends with the comment
        (["Public docs.", "@endinternal", "More."], ["Public docs.", "More."]),
        (["`@internal` hides notes.", "Mail me@internal.org."], ["`@internal` hides notes.", "Mail me@internal.org."]),
        (["Run `grep @internal src`.", "Public."], ["Run `grep @internal src`.", "Public."]),
        (["Use ``a", "@internal b`` here.", "Public."], ["Use ``a", "@internal b`` here.", "Public."]),
        (["```", "@internal", "", "x();", "```", "Public."], ["```", "@internal", "", "x();", "```", "Public."]),
        (["```x```", "@internal", "secret"], ["```x```"]),
        (["A stray ` here.", "", "@internal `secret`", "@endinternal", "Public."], ["A stray ` here.", "", "Public."]),
        (["@internal", "a stray ` secret.@endinternal", "Public `x`."], ["Public `x`."]),
        ([r"Public.\n@internal secret", "secret"], ["Public."]),
        ([r"Public.@n@internal secret\n@endinternal More."], ["Public.", "More."]),
        (["Public (@internal secret @endinternal) docs."], ["Public () docs."]),
        ([r"Write @@internal or \\internal.", "Public."], [r"Write @@internal or \\internal.", "Public."]),
    ],
)
def test_internal_notes_dropped(lines, expected):
    assert comments.translated(lines) == expected


def test_internal_notes_and_code_blocks():
    example = ["@code", "@internal", "x();", "@endinternal", "@endcode"]
    fence = "```c\n@internal\nx();\n@endinternal\n```"
    assert comments.clean(["Public docs.", *example]) == f"Public docs.\n{fence}"
    # A code block inside the notes goes with them, and does not end them.
    assert comments.clean(["Public docs.", "@internal", *example, "secret", "@endinternal", "More."]) == (
        "Public docs.\nMore."
    )


def test_section_headings():
    assert comments.translated(
        [
            "@section overview Overview",
            "@subsection usage Usage",
            "@subsubsection details Details",
            "\\section intro Intro",
            "\\subsection setup Setup",
            "\\subsubsection notes Notes",
        ]
    ) == ["## Overview", "### Usage", "#### Details", "## Intro", "### Setup", "#### Notes"]
    assert (
        comments.clean(
            [
                "@section overview Overview",
                "@code",
                "@section raw Raw",
                "@endcode",
            ]
        )
        == "## Overview\n```c\n@section raw Raw\n```"
    )


def test_anchor_and_headerfile_metadata_dropped():
    assert comments.translated(
        [
            "@headerfile foo.h",
            "\\headerfile bar.h",
            "@anchor my_id",
            "\\anchor other_id",
            "API docs.",
        ]
    ) == ["API docs."]
    assert (
        comments.clean(
            [
                "@headerfile foo.h",
                "@anchor my_id",
                "API docs.",
                "@code",
                "@headerfile inside.h",
                "@anchor inside_id",
                "@endcode",
            ]
        )
        == "API docs.\n```c\n@headerfile inside.h\n@anchor inside_id\n```"
    )


def test_doxygen_include_snippet_and_test_metadata_dropped_but_kept_in_code():
    assert comments.translated(
        [
            "@include ex.c",
            r"\include more.c",
            "@snippet ex.c example",
            r"\snippet more.c another_example",
            "@test check_foo",
            r"\test check_bar",
            "API docs.",
        ]
    ) == ["API docs."]
    assert (
        comments.clean(
            [
                "Summary.",
                "@include outside.c",
                "@code",
                "@include inside.c",
                "@snippet sample.c block",
                "@test raw_example",
                "@endcode",
                "More docs.",
            ]
        )
        == "Summary.\n```c\n@include inside.c\n@snippet sample.c block\n@test raw_example\n```\nMore docs."
    )


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_images_and_dot_blocks(prefix):
    diagram = [f"{prefix}image html fig.png", f'{prefix}dot "Graph"', "digraph { A -> B }", f"{prefix}enddot"]
    assert comments.translated(["Before.", *diagram, "After."]) == ["Before.", "After."]
    assert comments.clean([*diagram, "@code", *diagram, "@endcode"]) == "\n".join(["```c", *diagram, "```"])


def test_doxygen_diagrams_leave_surrounding_docs_alone():
    lines = ["@dot", "digraph {}", "@enddot", "@note Read this.", r"  \dot digraph {} \enddot", "@dotfile graph.dot"]
    assert comments.translated(lines) == ["Note: Read this.", "@dotfile graph.dot"]
    assert comments.translated(["@dot", "Still public."]) == ["@dot", "Still public."]


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_diagrams_inside_markdown_examples(fence):
    example = [fence + "text", "@image html inside.png", "@dot", "digraph {}", "@enddot", fence]
    assert comments.without_diagrams([*example, "@image html outside.png"]) == example


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_license_and_name_metadata(prefix):
    tags = [f"{prefix}license MIT", f"{prefix}name Helpers"]
    assert comments.translated([*tags, "Summary.", "@namespace api"]) == ["Summary.", "@namespace api"]
    assert comments.clean(["@code", *tags, "@endcode"]) == "\n".join(["```c", *tags, "```"])


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_license_and_name_inside_markdown_examples(fence):
    example = [fence + "text", "@license MIT", r"\name Helpers", fence]
    assert comments.translated([*example, "@name Outside"]) == example


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_license_and_name_literal_markdown_lines(fence):
    example = [fence, "@name Example @param x literal", r"\license MIT @ref xyz", fence]
    assert comments.translated(["@license Outside", *example, "@name Outside"]) == example
