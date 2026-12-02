"""Markdown-lite rendering for chat bubbles (pure functions, no Qt)."""

from shincad.gui.chat_markdown import markdown_to_html


def test_paragraphs_lists_bold_and_code():
    html = markdown_to_html("**大小** 是 `10 mm`\n\n- 一\n- 二\n\n1. 甲\n2. 乙")
    assert "<b>大小</b>" in html and "10 mm" in html and "Consolas" in html
    assert html.count("<ul") == 1 and html.count("<ol") == 1 and html.count("<li>") == 4


def test_markup_in_the_text_is_escaped():
    html = markdown_to_html("<script>alert(1)</script> & <b>x</b>")
    assert "<script>" not in html and "&lt;script&gt;" in html and "&amp;" in html


def test_code_fence_is_kept_verbatim_even_when_unfinished():
    html = markdown_to_html("說明\n```python\nx = 1 * 2 * 3\n- not a list\n")
    assert "x = 1 * 2 * 3" in html and "<li>" not in html and "<pre" in html


def test_stars_inside_code_are_not_emphasis():
    html = markdown_to_html("用 `a*b*c` 計算")
    assert "<i>" not in html and "a*b*c" in html


def test_heading_becomes_bold_paragraph():
    assert "<b>結果</b>" in markdown_to_html("## 結果")
