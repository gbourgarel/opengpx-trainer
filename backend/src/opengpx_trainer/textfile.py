"""Text of an imported file (GPX, ZWO, ERG / MRC), whatever its encoding."""

from __future__ import annotations

import codecs
import re

_DECLARED = re.compile(rb"""^\s*<\?xml[^>]*?encoding\s*=\s*["']([A-Za-z0-9._-]+)["']""")


def decode_text(data: bytes) -> str:
    """UTF-16 is told by its first bytes; UTF-8 is tried next (accents in another encoding are
    practically never valid UTF-8, and files wrongly declared exist), then the encoding of the
    XML declaration, then Windows Western European."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    if data.startswith((b"<\0", b"\0<")):  # UTF-16 without byte order mark
        return data.decode("utf-16-le" if data[1] == 0 else "utf-16-be", errors="replace")
    declared = _DECLARED.match(data)
    for encoding in ("utf-8-sig", declared[1].decode() if declared else None):
        if encoding is None:
            continue
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            pass  # not that one, or an unknown name
    return data.decode("cp1252", errors="replace")
