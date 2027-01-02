"""Comments that must go to the right declaration, or to none."""

import pytest
from clang import cindex

from blood_bindgen import comments, doxygen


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
    "doxygen_seealso_line_start": (
        "/** Summary.\n * @seealso foo\n * \\seealso bar\n */\nint f(void);\n",
        {"f": "Summary.\nSee also: foo\nSee also: bar"},
    ),
    "doxygen_seealso_midline": (
        "/** Summary. @seealso foo and \\seealso bar. */\nint f(void);\n",
        {"f": "Summary.\nSee also: foo and\nSee also: bar."},
    ),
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
    "param_dash_separator": (
        "/** Sizes it. @param n - the size\n * @param[in] m - the count */\nint f(int n, int m);\n",
        {"f": "Sizes it.\n`n`: the size\n`m`: the count"},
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
        {"old_draw": "Deprecated: use draw"},
    ),
    "deprecated_macro": (
        '#define OLD(name) __attribute__((deprecated("use " #name)))\n'
        "/** Draws a line. */\nOLD(draw) void old(void);\nvoid old(void);\n",
        {"old": "Draws a line.\nDeprecated: use draw"},
    ),
    "deprecated_empty_message": (
        'void old(void) __attribute__((deprecated("")));\n',
        {"old": "Deprecated."},
    ),
    "deprecated_line_break": (
        'void old(void) __attribute__((deprecated("use\\ndraw")));\n',
        {"old": "Deprecated: use draw"},
    ),
    "deprecated_already_documented": (
        '/** @deprecated use draw instead. */\nvoid old(void) __attribute__((deprecated("use draw")));\n',
        {"old": "Deprecated: use draw instead."},
    ),
    "deprecated_type_and_variable": (
        'struct __attribute__((deprecated("use Point"))) Old { int x; };\n'
        'extern int limit __attribute__((deprecated("use max")));\n',
        {"Old": "Deprecated: use Point", "limit": "Deprecated: use max"},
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
    "deprecated_bare_note_with_message": (
        '/* Deprecated. */\nvoid old(void) __attribute__((deprecated("use g")));\n',
        {"old": "Deprecated: use g"},
    ),
    "deprecated_keep_existing_explanation": (
        '/* Deprecated. Use draw2 instead. */\nvoid old(void) __attribute__((deprecated("use g")));\n',
        {"old": "Deprecated. Use draw2 instead."},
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
    assert doxygen.translated(lines) == expected_lines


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
    assert doxygen.translated(lines) == expected


def test_internal_notes_and_code_blocks():
    example = ["@code", "@internal", "x();", "@endinternal", "@endcode"]
    fence = "```c\n@internal\nx();\n@endinternal\n```"
    assert doxygen.clean(["Public docs.", *example]) == f"Public docs.\n{fence}"
    # A code block inside the notes goes with them, and does not end them.
    assert doxygen.clean(["Public docs.", "@internal", *example, "secret", "@endinternal", "More."]) == (
        "Public docs.\nMore."
    )


def test_section_headings():
    assert doxygen.translated(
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
        doxygen.clean(
            [
                "@section overview Overview",
                "@code",
                "@section raw Raw",
                "@endcode",
            ]
        )
        == "## Overview\n```c\n@section raw Raw\n```"
    )


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_inline_anchor_is_hidden_outside_code(prefix):
    line = f"Opens it. {prefix}anchor here Then reads."
    html = f"foo {prefix}anchor bar"
    bad = f"Opens it. {prefix}anchor foo--bar Then reads."
    assert doxygen.translated([line]) == ["Opens it. Then reads."]
    assert doxygen.translated([bad]) == [bad]
    assert doxygen.translated([f"See {prefix}anchor part-1 `{line}`"]) == [f"See `{line}`"]
    assert doxygen.translated([f"See <code>{html}</code>"]) == [f"See `{html}`"]
    assert doxygen.translated([f'See <code class="x">{html}</code> {prefix}anchor gone']) == [f"See `{html}`"]
    assert doxygen.translated([f"See <tt>{html}</tt>"]) == [f"See `{html}`"]
    tick = f"<code>`x` {prefix}anchor bar</code>"
    assert doxygen.translated([f"See {tick}"]) == [f"See {tick}"]
    assert doxygen.translated(["@code", line, "@endcode", "```", line, "```"]) == [
        "```c",
        line,
        "```",
        "```",
        line,
        "```",
    ]


def test_anchor_and_headerfile_metadata_dropped():
    assert doxygen.translated(
        [
            "@headerfile foo.h",
            "\\headerfile bar.h",
            "@anchor my_id",
            "\\anchor other_id",
            "API docs.",
        ]
    ) == ["API docs."]
    assert (
        doxygen.clean(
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


@pytest.mark.parametrize("prefix", ["@", "\\"])
@pytest.mark.parametrize("command", ["noexcept", "noreturn", "nullptr"])
def test_doxygen_n_commands_are_not_line_breaks(prefix, command):
    sentence = f"Before {prefix}{command} after."
    assert doxygen.translated([f"{sentence}{prefix}nNext sentence."]) == [sentence, "Next sentence."]


def test_doxygen_include_snippet_and_test_metadata_dropped_but_kept_in_code():
    assert doxygen.translated(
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
        doxygen.clean(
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
    assert doxygen.translated(["Before.", *diagram, "After."]) == ["Before.", "After."]
    assert doxygen.clean([*diagram, "@code", *diagram, "@endcode"]) == "\n".join(["```c", *diagram, "```"])


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_msc_blocks(prefix):
    block = [f"{prefix}msc", 'A -> B [label="hi"];', f"{prefix}endmsc"]
    assert doxygen.translated(["Before.", *block, "After."]) == ["Before.", "After."]
    assert doxygen.translated([" ".join(block), "Summary."]) == ["Summary."]
    assert doxygen.translated([f"{prefix}msc", "Still public."]) == [f"{prefix}msc", "Still public."]
    assert doxygen.clean([*block, "@code", *block, "@endcode"]) == "\n".join(["```c", *block, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", *block, fence]
        assert doxygen.translated([*example, *block]) == example


def test_doxygen_diagrams_leave_surrounding_docs_alone():
    lines = ["@dot", "digraph {}", "@enddot", "@note Read this.", r"  \dot digraph {} \enddot", "@dotfile graph.dot"]
    assert doxygen.translated(lines) == ["Note: Read this."]
    assert doxygen.translated(["@dot", "Still public."]) == ["@dot", "Still public."]


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_diagrams_inside_markdown_examples(fence):
    example = [fence + "text", "@image html inside.png", "@dot", "digraph {}", "@enddot", fence]
    assert doxygen.without_diagrams([*example, "@image html outside.png"]) == example


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_display_math_blocks(prefix):
    block = [f"{prefix}f[", "x^2 + y^2 = z^2", f"{prefix}f]"]
    assert doxygen.translated(["Before.", *block, "After."]) == ["Before.", "After."]
    assert doxygen.translated([f"{prefix}f[ x^2 {prefix}f]", "Summary."]) == ["Summary."]
    assert doxygen.translated([f"{prefix}f[x^2{prefix}f]", "Summary."]) == ["Summary."]
    assert doxygen.translated([f"{prefix}f[", "x^2", "Kept."]) == [f"{prefix}f[", "x^2", "Kept."]
    assert doxygen.clean(["@code", *block, "@endcode"]) == "\n".join(["```c", *block, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", *block, fence]
        assert doxygen.translated([*example, *block]) == example


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_inline_math(prefix):
    formula = f"{prefix}f$ x_0 {prefix}f$"
    gradient = f"{prefix}f$\\nabla f{prefix}f$"
    assert doxygen.translated([f"Use {formula} and {gradient}."]) == ["Use `x_0` and `\\nabla f`."]
    assert doxygen.translated([f"`{formula}`.", f"{formula} itself."]) == [
        f"`{formula}`.",
        "`x_0` itself.",
    ]
    unmatched = f"An unmatched {prefix}f$x."
    assert doxygen.translated([unmatched]) == [unmatched]
    empty = f"{prefix}f${prefix}f$"
    assert doxygen.translated([f"{empty} and {formula}"]) == [f"{empty} and `x_0`"]
    assert doxygen.clean(["@code", formula, "@endcode"]) == "\n".join(["```c", formula, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", formula, fence]
        assert doxygen.translated([*example, formula]) == [*example, "`x_0`"]


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_inline_math_multiline(prefix):
    marker = f"{prefix}f$"
    assert doxygen.translated([f"{marker} m_{{lcg}} =", f"2 {marker}, sets {marker} x_{{-r}} {marker}."]) == [
        "`m_{lcg} = 2`, sets `x_{-r}`."
    ]
    for blank in ("", "   "):
        assert doxygen.translated([f"Unmatched {marker}x", blank, f"Next {marker}y{marker}."]) == [
            f"Unmatched {marker}x",
            blank,
            "Next `y`.",
        ]


def test_doxygen_inline_math_mixed_prefixes():
    assert doxygen.translated([r"The size is @f$1@f$ and the rate is \f$r\f$."]) == [
        "The size is `1` and the rate is `r`."
    ]


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_inline_math_parens(prefix):
    formula = f"{prefix}f(x^2{prefix}f)"
    spaced = f"{prefix}f( x_0 {prefix}f)"
    gradient = f"{prefix}f(\\nabla f{prefix}f)"
    nested = f"{prefix}f(f(x) = (a + b){prefix}f)"
    assert doxygen.translated([f"Takes {formula} steps."]) == ["Takes `x^2` steps."]
    assert doxygen.translated([f"Use {spaced}, {gradient}, and {nested}."]) == [
        "Use `x_0`, `\\nabla f`, and `f(x) = (a + b)`."
    ]
    assert doxygen.translated([f"`{formula}`.", f"{formula} itself."]) == [
        f"`{formula}`.",
        "`x^2` itself.",
    ]
    unmatched = f"An unmatched {prefix}f(x."
    assert doxygen.translated([unmatched]) == [unmatched]
    mismatched_open = f"Keep {prefix}f(x{prefix}f$."
    mismatched_close = f"Keep {prefix}f$x{prefix}f)."
    assert doxygen.translated([mismatched_open]) == [mismatched_open]
    assert doxygen.translated([mismatched_close]) == [mismatched_close]
    empty = f"{prefix}f({prefix}f)"
    blank_empty = f"{prefix}f(   {prefix}f)"
    assert doxygen.translated([f"{empty} and {blank_empty} and {spaced}"]) == [f"{empty} and {blank_empty} and `x_0`"]
    assert doxygen.translated([f"foo{formula}"]) == [f"foo{formula}"]
    escaped = f"{prefix}{prefix}f(x^2{prefix}f)"
    assert doxygen.translated([escaped]) == [escaped]
    assert doxygen.translated([f"{prefix}f(a {prefix}{prefix}f) b{prefix}f)"]) == [f"`a {prefix}{prefix}f) b`"]
    assert doxygen.translated([f"First.{prefix}n{formula}"]) == ["First.", "`x^2`"]
    assert doxygen.clean(["@code", formula, "@endcode"]) == "\n".join(["```c", formula, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", formula, fence]
        assert doxygen.translated([*example, formula]) == [*example, "`x^2`"]


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_inline_math_parens_multiline(prefix):
    open_m, close_m = f"{prefix}f(", f"{prefix}f)"
    assert doxygen.translated([f"{open_m} m_{{lcg}} =", f"2 {close_m}, sets {open_m} x_{{-r}} {close_m}."]) == [
        "`m_{lcg} = 2`, sets `x_{-r}`."
    ]
    for blank in ("", "   "):
        assert doxygen.translated([f"Unmatched {open_m}x", blank, f"Next {open_m}y{close_m}."]) == [
            f"Unmatched {open_m}x",
            blank,
            "Next `y`.",
        ]


def test_doxygen_inline_math_parens_mixed_prefixes():
    assert doxygen.translated([r"The size is @f(1@f) and the rate is \f(r\f)."]) == [
        "The size is `1` and the rate is `r`."
    ]
    assert doxygen.without_diagrams(["Takes @f(x^2@f) steps."]) == ["Takes `x^2` steps."]


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_latex_math_env_blocks(prefix):
    block = [f"{prefix}f{{eqnarray*}}{{", r"x &= 1 \\", f"{prefix}f}}"]
    assert doxygen.translated(["Before.", *block, "After."]) == ["Before.", "After."]
    assert doxygen.translated([f"{prefix}f{{align}}{{ x = 1 {prefix}f}}", "Summary."]) == ["Summary."]
    assert doxygen.translated([f"{prefix}f{{align}}{{x=1{prefix}f}}", "Summary."]) == ["Summary."]
    assert doxygen.translated([f"{prefix}f{{align}}{{", "x = 1", "Kept."]) == [
        f"{prefix}f{{align}}{{",
        "x = 1",
        "Kept.",
    ]
    assert doxygen.clean(["@code", *block, "@endcode"]) == "\n".join(["```c", *block, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", *block, fence]
        assert doxygen.translated([*example, *block]) == example


@pytest.mark.parametrize("prefix", ["@", "\\"])
@pytest.mark.parametrize(
    ("tag", "body"),
    [
        ("htmlonly", "<b>raw</b>"),
        ("latexonly", r"\alpha"),
        ("rtfonly", r"{\b raw}"),
        ("docbookonly", "<emphasis>raw</emphasis>"),
        ("xmlonly", "<item/>"),
        ("manonly", "raw"),
    ],
)
def test_doxygen_raw_formats(prefix, tag, body):
    block = [f"{prefix}{tag}", body, f"{prefix}end{tag}"]
    inline = " ".join(block)
    assert doxygen.translated([f"Sets {inline} the value."]) == ["Sets the value."]
    assert doxygen.translated([f"{inline} After."]) == ["After."]
    assert doxygen.translated([f"Before. {inline}"]) == ["Before."]
    assert doxygen.translated([f"Keep {block[0]} raw"]) == [f"Keep {block[0]} raw"]
    assert doxygen.translated([block[0], "Still public."]) == [block[0], "Still public."]
    assert doxygen.clean(["@code", inline, "@endcode"]) == "\n".join(["```c", inline, "```"])
    assert doxygen.translated(["Before.", *block, "After."]) == ["Before.", "After."]
    assert doxygen.translated([" ".join(block), "Summary."]) == ["Summary."]
    assert doxygen.clean(["@code", *block, "@endcode"]) == "\n".join(["```c", *block, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", *block, inline, fence]
        assert doxygen.translated([*example, *block]) == example


def test_inline_raw_formats_in_code_spans():
    line = "Use `@htmlonly` to `@endhtmlonly`."
    assert doxygen.translated([line]) == [line]
    example = r"``\xmlonly `x` \endxmlonly``"
    assert doxygen.translated([f"See {example} @htmlonly hidden @endhtmlonly here."]) == [f"See {example} here."]
    lines = ["Use `this example:", "@htmlonly raw @endhtmlonly`."]
    assert doxygen.translated(lines) == lines
    assert doxygen.translated(["Keep @htmlonly and `@endhtmlonly`."]) == ["Keep @htmlonly and `@endhtmlonly`."]


def test_multiple_raw_formats_and_attached_end_commands():
    line = r"See \htmlonly&#x221E;\endhtmlonly infinity @xmlonly <x/>@endxmlonly."
    assert doxygen.translated([line]) == ["See infinity."]


def test_doxygen_raw_formats_require_matching_end():
    lines = ["@htmlonly", "Still public.", "@endlatexonly", "More docs."]
    assert doxygen.translated(lines) == lines
    assert doxygen.translated([*lines, r"\latexonly", "raw", r"\endlatexonly"]) == lines
    for tag in ("latexonly", "rtfonly", "docbookonly"):
        assert doxygen.translated([f"@{tag}", "Summary."]) == [f"@{tag}", "Summary."]
    assert doxygen.translated(["@htmlonly", "@dot", "digraph {}", "@enddot", "@endhtmlonly", "After."]) == ["After."]


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_license_and_name_metadata(prefix):
    tags = [f"{prefix}license MIT", f"{prefix}name Helpers"]
    assert doxygen.translated([*tags, "Summary.", "@namespace api"]) == ["Summary."]
    assert doxygen.clean(["@code", *tags, "@endcode"]) == "\n".join(["```c", *tags, "```"])


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_license_and_name_inside_markdown_examples(fence):
    example = [fence + "text", "@license MIT", r"\name Helpers", fence]
    assert doxygen.translated([*example, "@name Outside"]) == example


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_license_and_name_literal_markdown_lines(fence):
    example = [fence, "@name Example @param x literal", r"\license MIT @ref xyz", fence]
    assert doxygen.translated(["@license Outside", *example, "@name Outside"]) == example


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_display_layout_markers_dropped_but_kept_in_code(prefix):
    tags = [
        f"{prefix}hideinitializer",
        f"{prefix}showinitializer",
        f"{prefix}nosubgrouping",
        f"{prefix}tableofcontents",
    ]
    assert doxygen.translated([*tags, "Summary."]) == ["Summary."]
    assert doxygen.clean(["@code", *tags, "@endcode"]) == "\n".join(["```c", *tags, "```"])


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_snippet_control_markers_dropped_but_kept_in_code(prefix):
    tags = [
        f"{prefix}dontinclude foo.c",
        f"{prefix}skip foo",
        f"{prefix}skipline bar",
        f"{prefix}until baz",
    ]
    assert doxygen.translated([*tags, f"{prefix}skipping kept", "Wait until ready.", "Summary."]) == [
        f"{prefix}skipping kept",
        "Wait until ready.",
        "Summary.",
    ]
    assert doxygen.clean(["Summary.", *tags, "@code", *tags, "@endcode", "More docs."]) == "\n".join(
        ["Summary.", "```c", *tags, "```", "More docs."]
    )


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_doxygen_snippet_control_markers_kept_in_markdown_fences(fence):
    example = [
        fence + "text",
        "@dontinclude foo.c",
        r"\skip foo",
        "@skipline bar",
        r"\until baz",
        fence,
    ]
    assert doxygen.translated(["@dontinclude outside.c", *example, r"\until outside"]) == example


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_visibility_markers_dropped_but_kept_in_code(prefix):
    tags = [f"{prefix}static", f"{prefix}private", f"{prefix}protected", f"{prefix}public"]
    assert doxygen.translated([*tags, f"{prefix}static_note kept", "Summary."]) == [
        f"{prefix}static_note kept",
        "Summary.",
    ]
    assert doxygen.clean(["Summary.", *tags, "@code", *tags, "@endcode", "More docs."]) == "\n".join(
        ["Summary.", "```c", *tags, "```", "More docs."]
    )


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_doxygen_visibility_markers_kept_in_markdown_fences(fence):
    example = [fence + "text", "@static", r"\private", "@protected", r"\public", fence]
    assert doxygen.translated(["@static", *example, r"\public"]) == example


def test_without_diagrams_drops_xmlonly_and_manonly_blocks():
    from blood_bindgen.doxygen import without_diagrams

    lines = [
        "Before",
        "@xmlonly",
        "<para>raw xml</para>",
        "@endxmlonly",
        "Middle",
        r"\manonly",
        ".TH FOO 3",
        r"\endmanonly",
        "After",
        "```",
        "@xmlonly",
        "keep",
        "@endxmlonly",
        "```",
        "@manonly",
        "unmatched keeps following",
    ]
    assert without_diagrams(lines) == [
        "Before",
        "Middle",
        "After",
        "```",
        "@xmlonly",
        "keep",
        "@endxmlonly",
        "```",
        "@manonly",
        "unmatched keeps following",
    ]


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_more_metadata_dropped_but_kept_in_code(prefix):
    tags = [
        f"{prefix}mainpage Title",
        f"{prefix}page p1 Title",
        f"{prefix}subpage p2",
        f"{prefix}def FOO",
        f"{prefix}fn int f()",
        f"{prefix}var int x",
        f"{prefix}struct s",
        f"{prefix}typedef int t",
        f"{prefix}enum e",
        f"{prefix}union u",
        f"{prefix}category Cat",
        f"{prefix}protocol Proto",
        f"{prefix}interface Iface",
        f"{prefix}property p",
        f"{prefix}dir src",
        f"{prefix}namespace foo",
        f"{prefix}package bar",
        f"{prefix}module baz",
        f"{prefix}copybrief foo",
        f"{prefix}copydetails foo",
        f"{prefix}publicsection",
        f"{prefix}protectedsection",
        f"{prefix}privatesection",
        f"{prefix}bibliography",
        f"{prefix}line pattern",
        f"{prefix}verbinclude file.txt",
        f"{prefix}htmlinclude a.html",
        f"{prefix}latexinclude a.tex",
        f"{prefix}rtfinclude a.rtf",
        f"{prefix}docbookinclude a.xml",
        f"{prefix}xmlinclude a.xml",
        f"{prefix}maninclude a.man",
        f"{prefix}includelineno a.c",
        f"{prefix}snippetlineno a.c id",
        f"{prefix}includedoc a.md",
        f"{prefix}snippetdoc a.md id",
        f"{prefix}pure",
        f"{prefix}override",
        f"{prefix}final",
        f"{prefix}abstract",
        f"{prefix}sealed",
        f"{prefix}newpage",
        f"{prefix}addindex term",
        f"{prefix}noop",
        f"{prefix}related foo",
        f"{prefix}relatedalso bar",
        f"{prefix}extends Base",
        f"{prefix}implements IFoo",
    ]
    keep = [
        f"{prefix}pages kept",
        f"{prefix}default kept",
        f"{prefix}directory kept",
        f"{prefix}lines kept",
        f"{prefix}purely kept",
        f"{prefix}extended kept",
        f"{prefix}variables kept",
    ]
    assert doxygen.translated([*tags, *keep, "Summary."]) == [*keep, "Summary."]
    assert doxygen.clean(["Summary.", *tags, "@code", *tags, "@endcode", "More docs."]) == "\n".join(
        ["Summary.", "```c", *tags, "```", "More docs."]
    )
    for fence in ("```", "~~~"):
        example = [fence + "text", *tags, fence]
        assert doxygen.translated([*example, *tags]) == example


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_more_title_translations(prefix):
    assert doxygen.translated(
        [
            f"{prefix}authors Alice, Bob",
            f"{prefix}maintainer Bob",
            f"{prefix}important Do this.",
            f"{prefix}tip Use x.",
            f"{prefix}caution Careful.",
            "Summary. " + f"{prefix}tip Inline.",
        ]
    ) == [
        "Authors: Alice, Bob",
        "Maintainer: Bob",
        "Important: Do this.",
        "Tip: Use x.",
        "Caution: Careful.",
        "Summary.",
        "Tip: Inline.",
    ]


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_external_diagram_files_dropped(prefix):
    tags = [f"{prefix}mscfile a.msc", f"{prefix}dotfile a.dot", f"{prefix}diafile a.dia"]
    assert doxygen.translated([*tags, "Summary."]) == ["Summary."]
    assert doxygen.translated([*tags, "@note kept"]) == ["Note: kept"]
    assert doxygen.clean(["@code", *tags, "@endcode"]) == "\n".join(["```c", *tags, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", *tags, fence]
        assert doxygen.translated([*example, *tags]) == example


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_startuml_blocks(prefix):
    block = [f"{prefix}startuml", "A -> B", f"{prefix}enduml"]
    assert doxygen.translated(["Before.", *block, "After."]) == ["Before.", "After."]
    assert doxygen.translated([f"{prefix}startuml A -> B {prefix}enduml", "Summary."]) == ["Summary."]
    assert doxygen.translated([f"{prefix}startuml", "A -> B", "Kept."]) == [f"{prefix}startuml", "A -> B", "Kept."]
    assert doxygen.clean(["@code", *block, "@endcode"]) == "\n".join(["```c", *block, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", *block, fence]
        assert doxygen.translated([*example, *block]) == example


def test_translated_prose_drops_callgraph_directives():
    from blood_bindgen.doxygen import translated_prose

    lines = [
        "Summary.",
        "@callgraph",
        "@callergraph",
        r"\hidecallgraph",
        r"\hidecallergraph",
        "@callgrapher stays",
        "Done.",
    ]
    assert translated_prose(lines) == ["Summary.", "@callgrapher stays", "Done."]


def test_without_diagrams_drops_startdot_blocks():
    from blood_bindgen.doxygen import without_diagrams

    lines = [
        "Before",
        "@startdot",
        "digraph{}",
        "@enddot",
        "Mid",
        r"\startdot",
        "g",
        r"\enddot",
        "After",
        "@startdot",
        "unmatched",
    ]
    assert without_diagrams(lines) == ["Before", "Mid", "After", "@startdot", "unmatched"]


def test_translated_prose_drops_qualifier_raisevalue_vhdlflow():
    from blood_bindgen.doxygen import translated_prose

    assert translated_prose(["Keep", "@qualifier q", r"\raisevalue v", "@vhdlflow", "@qualifiers keep", "End"]) == [
        "Keep",
        "@qualifiers keep",
        "End",
    ]


def test_raisewarning_dropped_but_kept_in_code():
    warning = "@raisewarning The text of a warning."
    assert doxygen.translated(["Reads the file.", "", warning]) == ["Reads the file.", ""]
    assert doxygen.translated([r"\raisewarning text", "@raisewarnings keep"]) == ["@raisewarnings keep"]
    example = ["`@raisewarning`", "```", warning, "```"]
    assert doxygen.translated(example) == example
    assert doxygen.translated(["@code", warning, "@endcode"]) == ["```c", warning, "```"]


def test_without_diagrams_drops_secreflist_blocks():
    from blood_bindgen.doxygen import without_diagrams

    lines = [
        "Before",
        "@secreflist",
        "item",
        "@endsecreflist",
        "Mid",
        r"\secreflist",
        "x",
        r"\endsecreflist",
        "After",
        "@secreflist",
        "unmatched",
    ]
    assert without_diagrams(lines) == ["Before", "Mid", "After", "@secreflist", "unmatched"]


def test_translated_prose_maps_throw_and_raises():
    from blood_bindgen.doxygen import translated_prose

    assert translated_prose(["@throw std::bad_alloc OOM", r"\raises ValueError bad"]) == [
        "Throws: std::bad_alloc OOM",
        "Throws: ValueError bad",
    ]


def test_translated_prose_translates_arg_alias():
    from blood_bindgen.doxygen import translated_prose

    assert translated_prose(["@arg x value", r"\arg y other", "@argument stays"]) == [
        "`x`: value",
        "`y`: other",
        "@argument stays",
    ]


def test_translated_prose_drops_refitem_and_emoji():
    from blood_bindgen.doxygen import translated_prose

    assert translated_prose(["Keep", "@emoji :smile:", r"\refitem sec Label", "@emojis keep", "End"]) == [
        "Keep",
        "@emojis keep",
        "End",
    ]


def test_translated_prose_headings_subsubsubsection_and_paragraph():
    from blood_bindgen.doxygen import translated_prose

    assert translated_prose(["@subsubsubsection s4 Title", r"\paragraph p Heading"]) == [
        "##### Title",
        "###### Heading",
    ]


@pytest.mark.parametrize(
    "prefix",
    ["@", "\\"],
)
def test_more_doxygen_metadata_and_headings(prefix):
    drop = [
        f"{prefix}relatesalso Foo",
        f"{prefix}concept MyConcept",
        f"{prefix}satisfies C",
        f"{prefix}verifies C",
        f"{prefix}requirement R",
        f"{prefix}showrefs",
        f"{prefix}showrefby",
        f"{prefix}hiderefs",
        f"{prefix}hiderefby",
        f"{prefix}includegraph",
        f"{prefix}includedbygraph",
        f"{prefix}hideincludegraph",
        f"{prefix}hideincludedbygraph",
        f"{prefix}directorygraph",
        f"{prefix}hidedirectorygraph",
        f"{prefix}groupgraph",
        f"{prefix}hidegroupgraph",
        f"{prefix}showenumvalues",
        f"{prefix}hideenumvalues",
        f"{prefix}showdate",
        f"{prefix}fileinfo",
        f"{prefix}lineinfo",
    ]
    keep = [f"{prefix}concepts kept", f"{prefix}showrefs_extra kept", f"{prefix}showdate_extra kept"]
    assert doxygen.translated([*drop, *keep, "Summary."]) == [*keep, "Summary."]
    assert doxygen.translated(
        [
            f"{prefix}subparagraph p Title",
            f"{prefix}subsubparagraph s Title",
        ]
    ) == ["###### Title", "###### Title"]
    assert doxygen.clean(["@code", *drop, "@endcode"]) == "\n".join(["```c", *drop, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", *drop, fence]
        assert doxygen.translated([*example, *drop]) == example


@pytest.mark.parametrize(
    "prefix",
    ["@", "\\"],
)
def test_mermaid_and_external_diagram_files(prefix):
    block = [f"{prefix}mermaid", "graph TD", f"{prefix}endmermaid"]
    assert doxygen.translated(["Before.", *block, "After."]) == ["Before.", "After."]
    assert doxygen.translated([f"{prefix}mermaid graph TD {prefix}endmermaid", "Summary."]) == ["Summary."]
    assert doxygen.translated([f"{prefix}mermaid", "graph TD", "Kept."]) == [f"{prefix}mermaid", "graph TD", "Kept."]
    tags = [f"{prefix}mermaidfile a.mmd", f"{prefix}plantumlfile a.puml"]
    assert doxygen.translated([*tags, "Summary."]) == ["Summary."]
    assert doxygen.clean(["@code", *block, *tags, "@endcode"]) == "\n".join(["```c", *block, *tags, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", *block, *tags, fence]
        assert doxygen.translated([*example, *block, *tags]) == example


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_remaining_doxygen_entity_and_graph_markers(prefix):
    tags = [
        f"{prefix}record Foo",
        f"{prefix}field int x",
        f"{prefix}idlexcept E",
        f"{prefix}collaborationgraph",
        f"{prefix}hidecollaborationgraph",
        f"{prefix}inheritancegraph",
        f"{prefix}hideinheritancegraph",
        f"{prefix}showinlinesource",
        f"{prefix}hideinlinesource",
        f'{prefix}xrefitem alias "heading" "list"',
    ]
    assert doxygen.translated([*tags, "Summary."]) == ["Summary."]
    assert doxygen.translated([*tags, f"{prefix}records kept"]) == [f"{prefix}records kept"]
    assert doxygen.clean(["@code", *tags, "@endcode"]) == "\n".join(["```c", *tags, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", *tags, fence]
        assert doxygen.translated([*example, *tags]) == example


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_doxygen_structural_and_conditional_directives(prefix):
    tags = [
        f"{prefix}class Foo",
        f"{prefix}file foo.h",
        f"{prefix}defgroup g Title",
        f"{prefix}addtogroup g Title",
        f"{prefix}weakgroup g Title",
        f"{prefix}if DOXYGEN",
        f"{prefix}ifnot DOXYGEN",
        f"{prefix}elseif OTHER",
        f"{prefix}else",
        f"{prefix}endif",
    ]
    assert doxygen.translated([*tags, "content", "Summary."]) == ["content", "Summary."]
    keep = [f"{prefix}classified stays", f"{prefix}filename stays", f"{prefix}ifx stays", f"{prefix}elsewhere stays"]
    assert doxygen.translated([*tags, *keep]) == keep
    assert doxygen.clean(["@code", *tags, "@endcode"]) == "\n".join(["```c", *tags, "```"])
    for fence in ("```", "~~~"):
        example = [fence + "text", *tags, fence]
        assert doxygen.translated([*example, *tags]) == example


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # A code span and a Markdown example are literal, whatever they hold.
        ("Write `@c NULL`, `@code` or `see @ref x`.", "Write `@c NULL`, `@code` or `see @ref x`."),
        ("Write `x @note y` here.", "Write `x @note y` here."),
        ("```\n@code\n\n\n@param x y\n```\n@note Z", "```\n@code\n\n\n@param x y\n```\nNote: Z"),
        # In `word' the backtick only quotes.
        ("If set, `date' is local.\n@param x the `other' one", "If set, `date' is local.\n`x`: the `other' one"),
        (r"One of `:', `\n' and `?'.", r"One of `:', `\n' and `?'."),
        # An escaped mark begins no command.
        (r"The \\b is not matched, nor @@c x.", r"The \\b is not matched, nor @@c x."),
        # The comments of Linux and GLib write a parameter as `@name:`.
        ("@name: its name\n@code: error code\n@line: where", "@name: its name\n@code: error code\n@line: where"),
        ("@image: the image\n@struct:\n@note N", "@image: the image\nNote: N"),
        ("@note: Careful.\n@returns: 0", "Note: Careful.\nReturns: 0"),
        # Java has a `{@code x}` that needs no `@endcode`.
        ("An array of {@code n} boxes.\n@param n how many", "An array of `n` boxes.\n`n`: how many"),
        ("@brief\nOpens it.", "Opens it."),
        ("@code\nreturn x@endcode\n@note N", "```c\nreturn x\n```\nNote: N"),
        # A region may begin and end in the middle of a line.
        ("The line \\htmlonly<b>-1</b> to\n2\\endhtmlonly into two.", "The line\ninto two."),
        ("Where @f[ x^2 @f] holds.", "Where holds."),
        ("- one\n  @xmlonly <x/>@endxmlonly- two", "- one\n  - two"),
    ],
)
def test_block_and_inline_passes(source, expected):
    assert doxygen.clean(source.split("\n")) == expected


def test_each_command_has_one_meaning():
    items, lines = doxygen.by_command(doxygen.ITEMS), doxygen.by_command(doxygen.LINES)
    assert not items.keys() & lines.keys()
    assert not doxygen.DROPPED & doxygen.STARTS.keys()


def test_other_doxygen_escapes_in_prose():
    assert doxygen.translated([r"\&x \$HOME \"a\" \. \= \--"]) == ['&x $HOME "a" . = --']
    # Markdown needs these escapes to avoid an HTML tag or a quote.
    assert doxygen.translated([r"\<T\>", r"\> text"]) == [r"\<T\>", r"\> text"]
    assert doxygen.translated([r"`\&x`", "```c", r"\$HOME", "```"]) == [r"`\&x`", "```c", r"\$HOME", "```"]
    assert doxygen.clean(["@code", r"\&x", "@endcode"]) == "```c\n\\&x\n```"


def test_scope_and_pipe_escapes_in_prose():
    line = r"Use a\::b or x \| y."
    assert doxygen.translated([line]) == ["Use a::b or x | y."]
    assert doxygen.translated([r"\: \:: \| \|"]) == [r"\: :: | |"]
    assert doxygen.translated([r"\\:: \\|"]) == [r"\\:: \\|"]
    assert doxygen.translated(["`" + line + "`", "@code", line, "@endcode"]) == ["`" + line + "`", "```c", line, "```"]
    fence = ["```", line, "```"]
    assert doxygen.translated(fence) == fence


def test_escaped_pipes_do_not_split_markdown_table_cells():
    table = [r"Name | x \| y", "--- | ---", r"a | b \| c"]
    prose = r"Use x | y and a \| b."
    expected = "Use x | y and a | b."
    assert doxygen.translated([prose, "", *table, "", prose]) == [expected, "", *table, "", expected]


def test_doxygen_percent_and_hash_escapes():
    assert doxygen.translated([r"returns \%Foo and \#define"]) == ["returns %Foo and #define"]
    assert doxygen.translated([r"keep `\%Foo` and `\#define`"]) == [r"keep `\%Foo` and `\#define`"]
    assert doxygen.translated(["```c", r"\%Foo \#define", "```"]) == ["```c", r"\%Foo \#define", "```"]
    assert doxygen.clean(["@code", r"\%Foo \#define", "@endcode"]) == "```c\n\\%Foo \\#define\n```"
    assert doxygen.translated([r"keep @@internal and \%Bar"]) == ["keep @@internal and %Bar"]


def test_javadoc_code_tag():
    assert doxygen.translated(["Returns {@code NULL} at the end."]) == ["Returns `NULL` at the end."]
    assert doxygen.translated(["See {@code a} and {@code b}."]) == ["See `a` and `b`."]
    assert doxygen.translated(["Keep `{@code NULL}` literal."]) == ["Keep `{@code NULL}` literal."]
    assert doxygen.translated(["```c", "{@code NULL}", "```"]) == ["```c", "{@code NULL}", "```"]
    assert doxygen.clean(["@code", "{@code NULL}", "@endcode"]) == "```c\n{@code NULL}\n```"
    assert doxygen.translated(["{@code <b>x</b>} and {@code @ref foo}"]) == ["`<b>x</b>` and `@ref foo`"]
    assert doxygen.translated(["{@code } and {@code} and {@code a`b}"]) == ["{@code } and {@code} and {@code a`b}"]
    assert doxygen.translated(["{@code {a, b}}"]) == ["`{a, b}`"]
    assert doxygen.translated(["{@code {@code x}}"]) == ["`{@code x}`"]
    assert doxygen.translated(["{@code new int[]{1, 2}}"]) == ["`new int[]{1, 2}`"]


def test_html_br_line_breaks():
    assert doxygen.translated(["first<br>second", "line<br/>two", "a<br />b"]) == [
        "first",
        "second",
        "line",
        "two",
        "a",
        "b",
    ]
    assert doxygen.translated(["keep `<br>` literal"]) == ["keep `<br>` literal"]
    assert doxygen.translated(["```html", "a<br>b", "```"]) == ["```html", "a<br>b", "```"]
    assert doxygen.clean(["@code", "a<br/>b", "@endcode"]) == "```c\na<br/>b\n```"


def test_keyboard_and_sample_output():
    text = "Press <kbd>q</kbd> to see <samp>done</samp>."
    assert doxygen.translated([text]) == ["Press `q` to see `done`."]
    assert doxygen.translated(["<kbd>q</samp>"]) == ["<kbd>q</samp>"]
    literal = [f"`{text}`", "```html", text, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", text, "@endcode"]) == ["```c", text, "```"]


def test_html_inline_code_tags():
    assert doxygen.translated(["Returns <tt>0</tt> on success."]) == ["Returns `0` on success."]
    assert doxygen.translated(["Use <code>foo()</code> and <c>bar</c>."]) == ["Use `foo()` and `bar`."]
    assert doxygen.translated(["Unmatched <tt>foo and <tt>bar</code>."]) == ["Unmatched <tt>foo and <tt>bar</code>."]
    assert doxygen.translated(["keep `<tt>0</tt>` literal"]) == ["keep `<tt>0</tt>` literal"]
    assert doxygen.translated(["```html", "<code>x</code>", "```"]) == ["```html", "<code>x</code>", "```"]
    assert doxygen.clean(["@code", "<tt>x</tt>", "@endcode"]) == "```c\n<tt>x</tt>\n```"


@pytest.mark.parametrize(
    "source, expected",
    [
        ("Use <code>@c foo</code> now.", "Use <code>`foo`</code> now."),
        ("<tt>a `b` c</tt>", "<tt>a `b` c</tt>"),
        ("<code>x\n\ny</code>", "<code>x\n\ny</code>"),
        ("<TT> x </TT>", "`x`"),
        (r"Prints <tt>\%d</tt>.", "Prints `%d`."),
        ("<tt></tt>", "<tt></tt>"),
        ("std::vector<c>& a", "std::vector<c>& a"),
        ("One.<br>\nTwo.", "One.\nTwo."),
        ("@param x one<br/>two", "`x`: one\ntwo"),
        ('Prints "a<br>b".', 'Prints "a<br>b".'),
    ],
)
def test_html_beside_other_marks(source, expected):
    assert doxygen.clean(source.split("\n")) == expected


def test_html_lists_with_optional_end_tags():
    assert doxygen.translated(["<ul>", "<li>one</li>", "<li>two", "</ul>"]) == ["- one", "- two"]
    assert doxygen.translated(["<ol><li>one<li> two</li></ol>"]) == ["- one", "- two"]
    assert doxygen.translated(["before<li>one</li>after"]) == ["before", "- one", "after"]
    literal = "<li>one</li>"
    assert doxygen.translated(["`<li>`", "```html", literal, "```"]) == ["`<li>`", "```html", literal, "```"]
    assert doxygen.clean(["@code", literal, "@endcode"]) == "```c\n<li>one</li>\n```"


@pytest.mark.parametrize(
    "source, expected",
    [
        ("<b>Not</b> thread safe, <em>see</em> below.", "**Not** thread safe, *see* below."),
        ('<strong class="x">Never</strong> call it twice.', "**Never** call it twice."),
        ("<B id='a' title='a > b'>Read <em>this</em></b>", "**Read *this***"),
        ("<b><strong class=x>nested</strong></b>", "<b><strong class=x>nested</strong></b>"),
        ("<b class=x>wrong</strong>", "<b class=x>wrong</strong>"),
        ("Keep `<b class=x>literal</b>`.", "Keep `<b class=x>literal</b>`."),
        ("@code\n<b id=x>literal</b>\n@endcode", "```c\n<b id=x>literal</b>\n```"),
        ("~~~html\n<strong id=x>literal</strong>\n~~~", "~~~html\n<strong id=x>literal</strong>\n~~~"),
        ("<b><i>x</i></b>", "***x***"),
        ("<b>a <i>b</i> c</b>", "**a *b* c**"),
        ("<i><em>x</em></i>", "<i><em>x</em></i>"),
        ("<b><strong>x</strong></b>", "<b><strong>x</strong></b>"),
        ("<em>a <i>b</i> c</em>", "<em>a <i>b</i> c</em>"),
        ("<b><i><strong>x</strong></i></b>", "<b><i><strong>x</strong></i></b>"),
        ("<EM> <strong>first</strong> and <b>second</b> </em>", "***first** and **second***"),
        ("<b>one\n<i>two</i></b>", "**one\n*two***"),
        ("<b>a * <i>b</i></b>", "<b>a * <i>b</i></b>"),
        ("<b><i>char *</i></b>", "<b><i>char *</i></b>"),
        ("Keep `<b><i>x</i></b>`.", "Keep `<b><i>x</i></b>`."),
        ("@code\n<b><i>x</i></b>\n@endcode", "```c\n<b><i>x</i></b>\n```"),
        ("~~~html\n<b><i>x</i></b>\n~~~", "~~~html\n<b><i>x</i></b>\n~~~"),
        ("Use <STRONG> one word </strong> or <i> two </i>.", "Use **one word** or *two*."),
        ("<em>first\nsecond</em>", "*first\nsecond*"),
        ("<b>missing and <b>paired</b>", "<b>missing and **paired**"),
        ("<b>wrong</strong> and <i>open", "<b>wrong</strong> and <i>open"),
        ("<b></b> and <em>   </em>", "<b></b> and <em>   </em>"),
        ("<strong>one\n\ntwo</strong>", "<strong>one\n\ntwo</strong>"),
        ("Keep `<b>literal</b>` but <i>translate</i>.", "Keep `<b>literal</b>` but *translate*."),
        ("@code\n<em>literal</em>\n@endcode", "```c\n<em>literal</em>\n```"),
        ("```html\n<strong>literal</strong>\n```", "```html\n<strong>literal</strong>\n```"),
    ],
)
def test_html_emphasis(source, expected):
    assert doxygen.clean(source.split("\n")) == expected


@pytest.mark.parametrize(
    "line, expected",
    [
        ("@c std::size_t and @c -1", "`std::size_t` and `-1`"),
        ("@c std::size_t, @c -1.", "`std::size_t`, `-1`."),
        ("@p a::b::c.", "`a::b::c`."),
        ("@p x: the value", "`x`: the value"),
        ("@c foo()", "`foo`()"),
    ],
)
def test_code_span_takes_scope_and_sign(line, expected):
    assert doxygen.translated([line]) == [expected]


def test_doxygen_doxyconfig_dropped():
    assert doxygen.translated(["Reads the file.", "", "@doxyconfig PROJECT_NAME"]) == ["Reads the file.", ""]
    assert doxygen.translated(["Reads the file.", r"\doxyconfig PROJECT_NAME"]) == ["Reads the file."]
    assert doxygen.translated(["Keep `@doxyconfig PROJECT_NAME` literal."]) == [
        "Keep `@doxyconfig PROJECT_NAME` literal."
    ]
    assert doxygen.translated(["```", "@doxyconfig PROJECT_NAME", "```"]) == ["```", "@doxyconfig PROJECT_NAME", "```"]
    assert doxygen.clean(["@code", "@doxyconfig PROJECT_NAME", "@endcode"]) == "```c\n@doxyconfig PROJECT_NAME\n```"


def test_html_strikethrough():
    tags = "<del>old</del> <s>older</s> <strike>oldest</strike>"
    assert doxygen.translated([tags]) == ["~~old~~ ~~older~~ ~~oldest~~"]
    assert doxygen.translated(["<S> old </s> and <del>new</s>"]) == ["~~old~~ and <del>new</s>"]
    literal = [f"`{tags}`", "```html", tags, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", tags, "@endcode"]) == ["```c", tags, "```"]
    assert doxygen.translated(["<s>one", "", "two</s>"]) == ["<s>one", "", "two</s>"]


def test_html_links():
    assert doxygen.translated(['See <a href="https://x.org/a">the site</a>.']) == ["See [the site](https://x.org/a)."]
    assert doxygen.translated(["See <a href='https://x.org/a'>the site</a>."]) == ["See [the site](https://x.org/a)."]
    assert doxygen.translated(['<a href="https://x.org/a"></a>']) == ['<a href="https://x.org/a"></a>']
    assert doxygen.translated(['<a href="https://x.org/a b">bad</a>']) == ['<a href="https://x.org/a b">bad</a>']
    assert doxygen.translated(['<a href="https://x.org/a(1)">bad</a>']) == ['<a href="https://x.org/a(1)">bad</a>']
    assert doxygen.translated(['<a name="sec">here</a>']) == ['<a name="sec">here</a>']
    literal = '<a href="https://x.org/a">the site</a>'
    assert doxygen.translated([f"`{literal}`"]) == [f"`{literal}`"]
    assert doxygen.clean(["@code", literal, "@endcode"]) == f"```c\n{literal}\n```"
    assert doxygen.translated(["```html", literal, "```"]) == ["```html", literal, "```"]


def test_html_entities():
    assert doxygen.translated(["<tt>a &lt; b &amp;&amp; c &gt; d</tt>"]) == ["`a < b && c > d`"]
    assert doxygen.translated(["<code>&quot;hi&quot;</code>"]) == ['`"hi"`']
    assert doxygen.translated(["<c>x &amp; y</c>"]) == ["`x & y`"]
    assert doxygen.translated(["a &lt; b &amp;&amp; c &gt; d"]) == ["a &lt; b && c &gt; d"]
    assert doxygen.translated(["Say &quot;ok&quot;."]) == ['Say "ok".']
    literal = "a &lt; b &amp; c"
    assert doxygen.translated([f"`{literal}`"]) == [f"`{literal}`"]
    assert doxygen.clean(["@code", literal, "@endcode"]) == f"```c\n{literal}\n```"
    assert doxygen.translated(["```c", literal, "```"]) == ["```c", literal, "```"]


def test_html_pre_blocks():
    assert doxygen.translated(["<pre>", "a  b", "</pre>"]) == ["```", "a  b", "```"]
    assert doxygen.translated(["Before.", "<PRE>", "@note raw", "</PRE>", "After."]) == [
        "Before.",
        "```",
        "@note raw",
        "```",
        "After.",
    ]
    assert doxygen.translated(["<pre>", "unclosed"]) == ["<pre>", "unclosed"]
    assert doxygen.translated(["`<pre>a</pre>`"]) == ["`<pre>a</pre>`"]
    assert doxygen.clean(["@code", "<pre>a</pre>", "@endcode"]) == "```c\n<pre>a</pre>\n```"
    assert doxygen.translated(["```html", "<pre>a</pre>", "```"]) == ["```html", "<pre>a</pre>", "```"]


def test_html_pre_edge_cases():
    assert doxygen.translated(['<pre title="x>y">code</pre>']) == ["```", "code", "```"]
    assert doxygen.translated(["<pre> a </pre>"]) == ["```", " a ", "```"]
    assert doxygen.translated(["<pre-foo>x</pre-foo>", "<pre>y</pre>"]) == [
        "<pre-foo>x</pre-foo>",
        "```",
        "y",
        "```",
    ]


def test_array_parameter_names():
    line = "@param out[] The results"
    assert doxygen.translated([line]) == ["`out[]`: The results"]
    assert doxygen.translated([r"\param[out] out[4] The results"]) == ["`out[4]`: The results"]
    assert doxygen.translated(["@param out[4 Missing bracket"]) == ["@param out[4 Missing bracket"]
    literal = [f"`{line}`", "```", line, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", line, "@endcode"]) == ["```c", line, "```"]


def test_html_paragraphs():
    assert doxygen.translated(["One.<p>Two.</p>"]) == ["One.", "", "Two."]
    assert doxygen.translated(["One.", "<p>Two.</p>"]) == ["One.", "", "Two."]
    assert doxygen.translated(["<p>One.</p>"]) == ["One."]
    assert doxygen.translated(["One.<p>"]) == ["One."]
    assert doxygen.translated(["One.", "", "<p>Two.</p>"]) == ["One.", "", "Two."]
    assert doxygen.translated(["<P>One.</P><p>Two.</p>"]) == ["One.", "", "Two."]
    literal = "One.<p>Two.</p>"
    assert doxygen.translated([f"`{literal}`", "```html", literal, "```"]) == [
        f"`{literal}`",
        "```html",
        literal,
        "```",
    ]
    assert doxygen.clean(["@code", literal, "@endcode"]) == f"```c\n{literal}\n```"


def test_html_pre_blocks_526():
    assert doxygen.translated(["<pre>", "a  b", "</pre>"]) == ["```", "a  b", "```"]
    assert doxygen.translated(["Before.", "<PRE>", "@note kept", "x < y", "</PRE>", "After."]) == [
        "Before.",
        "```",
        "@note kept",
        "x < y",
        "```",
        "After.",
    ]
    assert doxygen.translated(["<pre>unclosed", "a  b"]) == ["<pre>unclosed", "a  b"]
    assert doxygen.translated(["Keep `<pre>x</pre>` literal."]) == ["Keep `<pre>x</pre>` literal."]
    assert doxygen.clean(["@code", "<pre>x</pre>", "@endcode"]) == "```c\n<pre>x</pre>\n```"
    assert doxygen.translated(["```html", "<pre>x</pre>", "```"]) == ["```html", "<pre>x</pre>", "```"]


def test_html_paragraphs_527():
    assert doxygen.translated(["One.<p>Two.</p>"]) == ["One.", "", "Two."]
    assert doxygen.translated(["<p>One.</p>"]) == ["One."]
    assert doxygen.translated(["One.<p>"]) == ["One."]
    assert doxygen.translated(["One.", "<p>", "Two."]) == ["One.", "", "Two."]
    assert doxygen.translated(["One.<P>Two.</P><p>Three.</p>"]) == ["One.", "", "Two.", "", "Three."]
    assert doxygen.translated(["Keep `<p>x</p>` literal."]) == ["Keep `<p>x</p>` literal."]
    assert doxygen.clean(["@code", "<p>x</p>", "@endcode"]) == "```c\n<p>x</p>\n```"
    assert doxygen.translated(["```html", "<p>x</p>", "```"]) == ["```html", "<p>x</p>", "```"]


def test_html_headings():
    assert doxygen.translated(["<h3>Errors</h3>", "It returns -1."]) == ["### Errors", "It returns -1."]
    for level in range(1, 7):
        assert doxygen.translated([f"<h{level}>Title</h{level}>"]) == ["#" * level + " Title"]
    assert doxygen.translated(['  <H2 id="api"> API </H2>']) == ["  ## API"]
    assert doxygen.translated(["<h2>Mismatch</h3>"]) == ["<h2>Mismatch</h3>"]
    literal = "<h3>Errors</h3>"
    example = [f"`{literal}`", "```html", literal, "```"]
    assert doxygen.translated(example) == example
    assert doxygen.translated(["@code", literal, "@endcode"]) == ["```c", literal, "```"]


def test_compact_param_direction():
    line = "@param[in]n The size"
    assert doxygen.translated([line]) == ["`n`: The size"]
    assert doxygen.translated([r"\param[in,out]buf The buffer"]) == ["`buf`: The buffer"]
    assert doxygen.translated(["@param[out] result The result"]) == ["`result`: The result"]
    literal = ["@paramname stays", f"`{line}`", "```", line, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", line, "@endcode"]) == ["```c", line, "```"]


def test_html_code_attributes():
    tag = '<code class="x">NULL</code>'
    assert doxygen.translated([f"Pass {tag}."]) == ["Pass `NULL`."]
    assert doxygen.translated(["<CODE title='a > b'>x &amp; y</code>"]) == ["`x & y`"]
    literal = [f"`{tag}`", "```html", tag, "```", "<code class=x>wrong</tt>"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", tag, "@endcode"]) == ["```c", tag, "```"]


@pytest.mark.parametrize("prefix", ["@", "\\"])
def test_pointer_param_name(prefix):
    example = [
        f"{prefix}param *out The result",
        f"{prefix}param [out] *buffer Output buffer",
        f"Literal: `{prefix}param *out The result`",
        f"{prefix}code",
        f"{prefix}param *out The result",
        f"{prefix}endcode",
    ]
    expected = [
        "`out`: The result",
        "`buffer`: Output buffer",
        f"Literal: `{prefix}param *out The result`",
        "```c",
        f"{prefix}param *out The result",
        "```",
    ]
    assert doxygen.translated(example) == expected


def test_html_comments_are_hidden_outside_code():
    comment = "<!-- internal -->"
    assert doxygen.translated([f"{comment} Opens the file."]) == ["Opens the file."]
    assert doxygen.translated([f"Use {comment} this."]) == ["Use this."]
    assert doxygen.translated(["First.", "<!-- two", "lines -->", "Last."]) == ["First.", "Last."]
    assert doxygen.translated(["<!-- incomplete"]) == ["<!-- incomplete"]
    literal = [f"`{comment}`", "```html", comment, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", comment, "@endcode"]) == ["```c", comment, "```"]


def test_html_comments_inside_inline_code_tags():
    for tag in ("code", "tt", "c", "kbd", "samp"):
        assert doxygen.translated([f"<{tag}><!-- internal --></{tag}>"]) == ["`<!-- internal -->`"]
        assert doxygen.translated([f"Use <{tag}><!-- hidden --></{tag}> now."]) == ["Use `<!-- hidden -->` now."]
    assert doxygen.translated(['<code class="x"><!-- internal --></code>']) == ["`<!-- internal -->`"]


def test_html_comment_mid_line_over_two_lines():
    assert doxygen.translated(["foo<!-- two", "lines -->bar"]) == ["foobar"]
    assert doxygen.translated(["foo<!--", "-->bar", "Last."]) == ["foobar", "Last."]


def test_escaped_html_comment_marker_is_literal():
    assert doxygen.translated([r"\<!-- internal -->"]) == [r"\<!-- internal -->"]
    assert doxygen.translated([r"before \<!-- x --> after"]) == [r"before \<!-- x --> after"]


def test_numbered_doxygen_items():
    items = ["-# Open the file.", "-# Read it."]
    assert doxygen.translated(items) == ["1. Open the file.", "1. Read it."]
    assert doxygen.translated(["  -# Nested"]) == ["  1. Nested"]
    prose = ["Keep -# inside text.", "-#tag", "`-# example`", "```", *items, "```"]
    assert doxygen.translated(prose) == prose
    assert doxygen.translated(["@code", *items, "@endcode"]) == ["```c", *items, "```"]
    assert doxygen.translated(["<code>", "-# x", "</code>"]) == ["`-# x`"]
    assert doxygen.translated(['<code title="a > b">', "-# x", "</code>"]) == ["`-# x`"]
    assert doxygen.translated(["<b>open", "-# x", "<b>closed</b>"]) == ["<b>open", "1. x", "**closed**"]


def test_html_numeric_entities():
    line = "It&#39;s &#x22;open&#x22;."
    assert doxygen.translated([line]) == ['It\'s "open".']
    assert doxygen.translated(["&#32;&#X7E;&#126;&#039;"]) == [" ~~'"]
    assert doxygen.translated(["&#60;tag&#62; &#x3c;b&#x3E; &#X3C;i&#X3e;"]) == [
        "&#60;tag&#62; &#x3c;b&#x3E; &#X3C;i&#X3e;"
    ]
    assert doxygen.translated(["&#31; &#127; &#128; &#x2014; &#38;quot;"]) == ["&#31; &#127; &#128; &#x2014; &quot;"]
    assert doxygen.translated(["<code>&#39;&#60;&#62;&#96;</code>"]) == ["`'<>&#96;`"]
    assert doxygen.translated(['@c "a&#96;b"']) == ['`"a&#96;b"`']
    assert doxygen.translated(['<a href="https://x.org/&#34;a&#34;">It&#39;s</a>']) == [
        "[It's](https://x.org/&#34;a&#34;)"
    ]
    assert doxygen.translated(['<b title="a &#34;b>c">bold</b>']) == ["**bold**"]
    assert doxygen.translated(["&#" + "0" * 5000 + "65;", "&#x" + "0" * 5000 + "41;"]) == ["A", "A"]
    assert doxygen.translated(["`foo' and &#39;bar&#39; and `baz'"]) == ["`foo' and 'bar' and `baz'"]
    assert doxygen.translated(["`a'", "", "&#39;b&#39;", "", "`c'"]) == ["`a'", "", "'b'", "", "`c'"]
    assert doxygen.translated(["arr[0](&#39;)"]) == ["arr[0](')"]
    literal = [f"`{line}`", "```", line, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", line, "@endcode"]) == ["```c", line, "```"]


def test_return_dash_separator():
    line = "@return - the size"
    assert doxygen.translated([line]) == ["Returns: the size"]
    assert doxygen.translated([r"\returns - the size", "@result: - the size"]) == ["Returns: the size"] * 2
    assert doxygen.translated(["@return -1 on error", "@return -"]) == ["Returns: -1 on error", "Returns: -"]
    literal = [f"`{line}`", "```", line, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", line, "@endcode"]) == ["```c", line, "```"]


def test_javadoc_link():
    link = "{@link io_close}"
    assert doxygen.translated([f"Close it with {link}."]) == ["Close it with `io_close`."]
    assert doxygen.translated(["See {@link IO#close() closing a handle} and {@link io_open}."]) == [
        "See closing a handle and `io_open`."
    ]
    assert doxygen.translated([f"`{link}` and {link}"]) == [f"`{link}` and `io_close`"]
    assert doxygen.clean(["@code", link, "@endcode"]) == f"```c\n{link}\n```"
    for fence in ("```", "~~~"):
        example = [fence + "text", link, fence]
        assert doxygen.translated([*example, link]) == [*example, "`io_close`"]
    assert doxygen.translated([f"<code>{link}</code> and {link}"]) == [f"`{link}` and `io_close`"]
    malformed = "{@link } and {@link #} and {@link unfinished"
    assert doxygen.translated([malformed]) == [malformed]


def test_retval_dash_separator():
    line = "@retval 0 - on success"
    assert doxygen.translated([line]) == ["Returns `0`: on success"]
    assert doxygen.translated(["@retval -1 - on error", "@retval 0 -1", "@retval 0 -"]) == [
        "Returns `-1`: on error",
        "Returns `0`: -1",
        "Returns `0`: -",
    ]
    literal = [f"`{line}`", "```", line, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", line, "@endcode"]) == ["```c", line, "```"]


def test_html_dash_entities():
    line = "A &mdash; B &ndash; C"
    assert doxygen.translated([line]) == ["A - B - C"]
    assert doxygen.translated([f"<code>{line}</code>"]) == ["`A - B - C`"]
    literal = [f"`{line}`", "```", line, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", line, "@endcode"]) == ["```c", line, "```"]


def test_doxygen_group_marks():
    assert doxygen.translated(["@defgroup io Input", "@{", "Reads and writes.", "@}"]) == ["Reads and writes."]
    assert doxygen.translated([r"  \{  ", "Body.", r"  \}  "]) == ["Body."]
    assert doxygen.translated(["@{"]) == []
    assert doxygen.translated(["Use @{ and @} for groups."]) == ["Use @{ and @} for groups."]
    literal = ["`@{`", "`@}`", "```", "@{", "@}", "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", "@{", "@}", "@endcode"]) == ["```c", "@{", "@}", "```"]


def test_param_colon():
    line = "@param n: the size"
    assert doxygen.translated([line]) == ["`n`: the size"]
    assert doxygen.translated(
        [r"\param[in] n: the size", "@param a,b: the sizes", "@param ...: extra", "@tparam T: the type"]
    ) == ["`n`: the size", "`a,b`: the sizes", "`...`: extra", "`T`: the type"]
    assert doxygen.translated(["Sizes it. @param n: the size"]) == ["Sizes it.", "`n`: the size"]
    literal = [f"`{line}`", "```", line, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", line, "@endcode"]) == ["```c", line, "```"]


def test_escaped_pipes_in_blockquoted_markdown_tables():
    table = ["> Name | Value", "> --- | ---", r"> a | x \| y"]
    prose = r"> Use a \| b."
    assert doxygen.translated([prose, ">", *table, ">", prose]) == ["> Use a | b.", ">", *table, ">", "> Use a | b."]
    nested = ["> > Name | Value", ">> --- | ---", r"> > a | x \| y"]
    assert doxygen.translated([*nested, r"> Use a \| b."]) == [*nested, "> Use a | b."]
    plain = ["Name | Value", "--- | ---", r"a | x \| y"]
    assert doxygen.translated([*table, *plain]) == [*table, *plain]
    assert doxygen.translated(["> Name | Value", "--- | ---", r"a | x \| y"]) == [
        "> Name | Value",
        "--- | ---",
        "a | x | y",
    ]
    assert doxygen.translated([*table, r"Use a \| b."]) == [*table, "Use a | b."]


def test_presentational_html_in_prose():
    line = '<center>Opens</center> <small>the</small> <span class="x">file</span>.'
    assert doxygen.translated([line]) == ["Opens the file."]
    for start, end in [("@code", "@endcode"), ("```", "```")]:
        assert line in doxygen.translated([start, line, end])
    assert doxygen.translated(["<code>&lt;span&gt;</code>"]) == ["`<span>`"]
    assert doxygen.translated(['<code><span class="x">file</span></code>']) == ['`<span class="x">file</span>`']
    assert doxygen.translated(["<code>users' &lt;span&gt;</code>"]) == ["`users' <span>`"]
    assert doxygen.translated([f"`{line}`"]) == [f"`{line}`"]


def test_doxygen_percent_link_suppressor():
    line = "Use %Buffer here."
    assert doxygen.translated([line]) == ["Use Buffer here."]
    assert doxygen.translated(["100% sure", r"\%Buffer", "<code>%d</code>", "<code>%Buffer</code>"]) == [
        "100% sure",
        "%Buffer",
        "`%d`",
        "`%Buffer`",
    ]
    assert doxygen.translated(['@c "%d"', '@p "%s"', "[x](https://x.org/%foo)", "https://x.org/%foo"]) == [
        '`"%d"`',
        '`"%s"`',
        "[x](https://x.org/%foo)",
        "https://x.org/%foo",
    ]
    assert doxygen.translated(['<a href="https://x.org/%foo">%Bar</a>']) == ["[Bar](https://x.org/%foo)"]
    assert doxygen.translated(['<a HREF="path/%Bar">link</a>', "[x](docs/%Bar.html)", "HTTPS://x.org/%Bar"]) == [
        "[link](path/%Bar)",
        "[x](docs/%Bar.html)",
        "HTTPS://x.org/%Bar",
    ]
    literal = [f"`{line}`", "`%d`", "```", line, "```"]
    assert doxygen.translated(literal) == literal
    assert doxygen.translated(["@code", line, "@endcode"]) == ["```c", line, "```"]
