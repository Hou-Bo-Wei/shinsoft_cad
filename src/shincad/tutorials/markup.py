"""The small text markup of lesson steps: paragraphs, ``**bold**``, ``- `` / ``1. `` lists, `` `code` `` (no Qt).

The text lesson keeps the markup as Markdown; the tutorial pane shows ``to_html``.
"""

from __future__ import annotations

import html
import re

__all__ = ["escape", "inline", "plain_text", "to_html"]

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+)`")
_BULLET = re.compile(r"^\s*[-*]\s+(.*)$")
_NUMBER = re.compile(r"^\s*\d+[.)]\s+(.*)$")


def escape(text: str) -> str:
    """``text`` made safe for HTML."""
    return html.escape(text, quote=False)


def inline(text: str) -> str:
    """One line of markup (``**bold**``, `` `code` ``) as HTML."""
    return _inline(text)


def _inline(text: str) -> str:
    escaped = html.escape(text, quote=False)
    escaped = _BOLD.sub(r"<b>\1</b>", escaped)
    return _CODE.sub(r"<code>\1</code>", escaped)


def to_html(text: str) -> str:
    """HTML for the paragraphs and lists of ``text`` (no ``<html>`` wrapper)."""
    out: list[str] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [line for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        if all(_BULLET.match(line) for line in lines):
            out.append("<ul>" + "".join(f"<li>{_inline(_BULLET.match(l).group(1))}</li>" for l in lines) + "</ul>")
        elif all(_NUMBER.match(line) for line in lines):
            out.append("<ol>" + "".join(f"<li>{_inline(_NUMBER.match(l).group(1))}</li>" for l in lines) + "</ol>")
        else:
            out.append("<p>" + "<br>".join(_inline(line.strip()) for line in lines) + "</p>")
    return "".join(out)


def plain_text(text: str) -> str:
    """``text`` without the markup (for tooltips and sentence counting)."""
    return _CODE.sub(r"\1", _BOLD.sub(r"\1", text))
