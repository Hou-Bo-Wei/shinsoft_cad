"""Markdown-lite to the HTML subset Qt's rich text understands (chat bubbles).

Supports paragraphs, ``#`` headings (shown bold), ``-``/``*``/``1.`` lists, fenced code blocks,
inline ``code`` and ``**bold**`` / ``*italic*``. Everything else is escaped text, so a model reply
can never inject markup.
"""

from __future__ import annotations

import html
import re

CODE_STYLE = "font-family:Consolas,'Courier New',monospace; background-color:#e6e8eb;"
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBER = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_HEADING = re.compile(r"^\s*#{1,6}\s+(.*)$")
_FENCE = re.compile(r"^\s*```")
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])")


def _inline(text: str) -> str:
    """Escape ``text`` and apply the inline styles; code spans are protected from the others."""
    spans: list[str] = []

    def keep_code(match: re.Match[str]) -> str:
        spans.append(f'<span style="{CODE_STYLE}">&nbsp;{html.escape(match.group(1))}&nbsp;</span>')
        return f"\x00{len(spans) - 1}\x00"

    text = _INLINE_CODE.sub(keep_code, text)
    text = html.escape(text, quote=False)
    text = _BOLD.sub(r"<b>\1</b>", text)
    text = _ITALIC.sub(r"<i>\1</i>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: spans[int(m.group(1))], text)


def markdown_to_html(text: str) -> str:
    """HTML for ``text``; an unfinished code fence (streaming) is rendered as code so far."""
    out: list[str] = []
    paragraph: list[str] = []
    items: list[str] = []
    list_tag = ""
    code: list[str] | None = None

    def flush_paragraph() -> None:
        if paragraph:
            out.append("<p style='margin:0 0 6px 0'>" + "<br>".join(_inline(line) for line in paragraph) + "</p>")
            paragraph.clear()

    def flush_list() -> None:
        nonlocal list_tag
        if items:
            body = "".join(f"<li>{_inline(item)}</li>" for item in items)
            out.append(f"<{list_tag} style='margin:0 0 6px 0'>{body}</{list_tag}>")
            items.clear()
        list_tag = ""

    def flush_code() -> None:
        nonlocal code
        if code is not None:
            body = html.escape("\n".join(code), quote=False)
            out.append(f"<pre style=\"{CODE_STYLE} white-space:pre-wrap; margin:0 0 6px 0\">{body}</pre>")
        code = None

    for line in text.replace("\r\n", "\n").split("\n"):
        if code is not None:
            if _FENCE.match(line):
                flush_code()
            else:
                code.append(line)
            continue
        if _FENCE.match(line):
            flush_paragraph()
            flush_list()
            code = []
            continue
        bullet, number = _BULLET.match(line), _NUMBER.match(line)
        if bullet or number:
            flush_paragraph()
            tag = "ul" if bullet else "ol"
            if list_tag and list_tag != tag:
                flush_list()
            list_tag = tag
            items.append((bullet or number).group(1))  # type: ignore[union-attr]
            continue
        flush_list()
        heading = _HEADING.match(line)
        if heading:
            flush_paragraph()
            out.append(f"<p style='margin:0 0 6px 0'><b>{_inline(heading.group(1))}</b></p>")
        elif not line.strip():
            flush_paragraph()
        else:
            paragraph.append(line)
    flush_paragraph()
    flush_list()
    flush_code()
    return "".join(out)
