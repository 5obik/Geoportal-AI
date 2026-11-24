"""Bezpieczne filtry formatowania treści wiadomości czatu w szablonach Django.

Safe formatting filters for rendering chat message contents in Django templates.
"""

import re
from html import escape

from django import template
from django.utils.safestring import SafeString, mark_safe

register = template.Library()

_BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")


@register.filter(name="render_chat_content")
def render_chat_content(value: str | None) -> SafeString:
    """Escapuje HTML, zamienia proste znaczniki **pogrubienia** i `kodu` oraz łamie linie.

    Escape HTML safely, render simple **bold** and `code` spans, and convert newlines to <br>.
    """
    escaped = escape(str(value or ""), quote=True)
    formatted = _INLINE_CODE_RE.sub(r"<code>\1</code>", escaped)
    formatted = _BOLD_RE.sub(r"<strong>\1</strong>", formatted)
    formatted = formatted.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")
    return mark_safe(formatted)  # noqa: S308
