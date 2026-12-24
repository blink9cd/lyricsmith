#!/usr/bin/env python3
"""Security and hardening tests for `html_page` (M-HP1, M-HP2, L-HP1).

Covers `extra_css` breakout refusal, `ParsedPage`/`page_problems` bypass defenses,
token validation on `anchor` and `css_class`, control-character escaping on text
arguments, and CSS backslash-newline continuation decoding.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import html_page  # noqa: E402 - import follows the sys.path bootstrap above
from html_page import Cell  # noqa: E402 - import follows the sys.path bootstrap above


class ExtraCssBreakoutTest(unittest.TestCase):
    """M-HP1: `extra_css` refuses case-insensitive `</style` breakout sequences."""

    def test_closing_style_tag_in_extra_css_raises(self) -> None:
        for bad in (
            "</style><script>alert(1)</script>",
            "p { color: red; }</STYLE>",
            "/* </StYlE */",
        ):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "extra_css"):
                    html_page.page(
                        title="T",
                        header=(),
                        main=(),
                        read_only="R.",
                        extra_css=bad,
                    )


class TokenAndControlEscapeTest(unittest.TestCase):
    """L-HP1: strict token validation and control-character escaping."""

    def test_invalid_css_class_raises(self) -> None:
        for bad in ("", 'a" onclick="x', "a\nb", "a<b", " a", "a "):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "css_class"):
                    html_page.row_markup((Cell("x"),), css_class=bad)

    def test_multi_token_css_class_is_accepted(self) -> None:
        self.assertEqual(
            html_page.row_markup((Cell("x"),), css_class="first warn-1"),
            '<tr class="first warn-1"><td>x</td></tr>',
        )

    def test_invalid_anchor_raises_in_summary_row_and_section(self) -> None:
        for bad in ("", 'a" onclick="x', "a b", "#a", "a\nb"):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "anchor"):
                    html_page.summary_row("H", 1, bad)
                with self.assertRaisesRegex(ValueError, "anchor"):
                    html_page.section(bad, "H", 1, "N.", [])

    def test_summary_row_validates_anchor_even_when_not_run(self) -> None:
        with self.assertRaisesRegex(ValueError, "anchor"):
            html_page.summary_row("H", None, 'bad"attr')

    def test_control_chars_are_escaped_across_builders(self) -> None:
        lines = html_page.table(("Col\x07",), [(Cell("x"),)])
        self.assertIn("<th>Col\\x07</th>", lines[1])

        row = html_page.summary_row("Head\x1b", 1, "h")
        self.assertEqual(row[0].markup, '<a href="#h">Head\\x1b</a>')

        sec = html_page.section("s", "H\x07", 1, 'Note\x0a"q"', [])
        self.assertIn('<h2>H\\x07 <span class="count">1</span></h2>', sec[1])
        self.assertEqual(sec[2], '<p class="note">Note\\x0a"q"</p>')

        doc = html_page.page(
            title="T\x07",
            header=(),
            main=(),
            read_only='R\x0a"q"',
            footer=('F\x1b"q"',),
            generator="G\x09",
        )
        self.assertIn("<title>T\\x07</title>", doc)
        self.assertIn('<meta name="generator" content="G\\x09">', doc)
        self.assertIn('<p>R\\x0a"q"</p>', doc)
        self.assertIn('<p>F\\x1b"q"</p>', doc)


class CssNewlineContinuationTest(unittest.TestCase):
    """L-HP1: CSS backslash-newline continuation decodes to empty string."""

    def test_backslash_newline_decodes_to_empty(self) -> None:
        for text in ("u\\\nrl(", "u\\\r\nrl(", "u\\\rrl(", "u\\\frl("):
            with self.subTest(text=text):
                self.assertEqual(html_page.css_unescaped(text), "url(")

    def test_backslash_newline_obfuscated_url_is_caught(self) -> None:
        page = "<style>p { background: u\\\nrl(x); }</style>"
        self.assertIn("fetches or runs: url(", html_page.page_problems(page))


class PageProblemsHardeningTest(unittest.TestCase):
    """M-HP2: `ParsedPage` and `page_problems` catch bypass vectors."""

    def test_processing_instruction_and_unknown_decl_are_recorded_as_markup(
        self,
    ) -> None:
        pi_page = '<?xml-stylesheet href="http://example.com/a.xsl"?><p>x</p>'
        self.assertIn("fetches or runs: http:", html_page.page_problems(pi_page))

        decl_page = "<![CDATA[<script>alert(1)</script>]]><p>x</p>"
        self.assertIn("fetches or runs: <script", html_page.page_problems(decl_page))

    def test_additional_url_attributes_are_flagged_as_sources(self) -> None:
        for page, source in (
            ('<applet codebase="http://x"></applet>', "codebase=http://x"),
            ('<object archive="a.jar"></object>', "archive=a.jar"),
            ('<object classid="clsid:123"></object>', "classid=clsid:123"),
            ('<head profile="p"></head>', "profile=p"),
            ('<link imagesrcset="a.png 2x">', "imagesrcset=a.png 2x"),
        ):
            with self.subTest(source=source):
                self.assertIn(f"source: {source}", html_page.page_problems(page))

    def test_svg_animation_targeting_url_attribute_is_flagged_as_source(self) -> None:
        for page, source in (
            (
                '<svg><set attributeName="href" to="javascript:alert(1)"></set></svg>',
                "to=javascript:alert(1)",
            ),
            (
                '<svg><animate attributeName="xlink:href" values="x;y"></animate></svg>',
                "values=x;y",
            ),
            (
                '<svg><animate attributeName=" SRC " from="a.png"></animate></svg>',
                "from=a.png",
            ),
            (
                '<svg><animate attributeName="href" by="x"></animate></svg>',
                "by=x",
            ),
        ):
            with self.subTest(source=source):
                self.assertIn(f"source: {source}", html_page.page_problems(page))

    def test_svg_animation_targeting_non_url_attribute_is_not_a_source(self) -> None:
        page = '<svg><set attributeName="fill" to="red"></set></svg>'
        self.assertEqual(html_page.page_problems(page), [])

    def test_expanded_fetching_schemes_are_caught(self) -> None:
        for scheme in (
            "data:",
            "vbscript:",
            "blob:",
            "file:",
            "ftp:",
            "ws:",
            "wss:",
        ):
            with self.subTest(scheme=scheme):
                page = f'<p title="{scheme}payload">x</p>'
                self.assertIn(
                    f"fetches or runs: {scheme}", html_page.page_problems(page)
                )

    def test_tab_cr_lf_inside_scheme_in_attribute_value_is_caught(self) -> None:
        for value, marker in (
            ("java\tscript:alert(1)", "javascript:"),
            ("java\r\nscript:alert(1)", "javascript:"),
            ("da\tta:text/html,x", "data:"),
        ):
            with self.subTest(value=value):
                page = f'<p title="{value}">x</p>'
                self.assertIn(
                    f"fetches or runs: {marker}", html_page.page_problems(page)
                )

    def test_whitespace_padded_refresh_http_equiv_is_caught(self) -> None:
        page = '<meta http-equiv="  Refresh \t" content="0; url=elsewhere">'
        self.assertEqual(
            html_page.page_problems(page), ["source: content=0; url=elsewhere"]
        )


if __name__ == "__main__":  # pragma: no cover - direct execution entry point
    unittest.main()
