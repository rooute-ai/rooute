"""Deterministic geometric glyph per report, derived from its slug.

Every tracker page gets its own poster-like motif, in the spirit of the
black-and-white geometric identity (circles, discs, stripes, cut shapes).
"""

from __future__ import annotations

import hashlib

from markupsafe import Markup


_SHAPES = [
    '<circle cx="50" cy="50" r="42"/>',
    '<path d="M8 50a42 42 0 0 1 84 0z"/>',
    '<circle cx="50" cy="50" r="42"/><circle cx="50" cy="50" r="22" fill="var(--paper)"/>',
    '<path d="M50 8a42 42 0 0 1 0 84z"/><path d="M50 26a24 24 0 0 1 0 48z" fill="var(--paper)"/>',
    '<rect x="8" y="8" width="84" height="84"/><circle cx="50" cy="50" r="26" fill="var(--paper)"/>',
    '<ellipse cx="50" cy="50" rx="18" ry="42"/>',
    '<path d="M8 8h42v84H8zM58 8h34v34H58z"/>',
    '<circle cx="50" cy="30" r="22"/><rect x="28" y="56" width="44" height="36"/>',
]


def _stripes(seed: int) -> str:
    count = 5 + seed % 5
    width = 84 / (count * 2 - 1)
    parts = []
    for i in range(count):
        x = 8 + i * width * 2
        parts.append(f'<rect x="{x:.2f}" y="8" width="{width:.2f}" height="84"/>')
    return "".join(parts)


def glyph_svg(slug: str) -> Markup:
    digest = hashlib.sha256(slug.encode()).digest()
    shape_index = digest[0] % (len(_SHAPES) + 1)
    if shape_index == len(_SHAPES):
        body = _stripes(digest[1])
    else:
        body = _SHAPES[shape_index]
    rotate = (digest[2] % 4) * 90
    return Markup(
        f'<svg class="glyph" viewBox="0 0 100 100" aria-hidden="true" focusable="false">'
        f'<g transform="rotate({rotate} 50 50)" fill="currentColor">{body}</g></svg>'
    )
