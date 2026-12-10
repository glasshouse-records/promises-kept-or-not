"""Repair bare ampersands in filer XML before it is parsed.

Some filers write "AT&T INC" without escaping the '&'. The parsers stream
with lxml ``recover=True``, which silently DELETES text at such a spot:
"AT&T INC" becomes "AT INC", "PROCTER & GAMBLE" becomes "PROCTER  GAMBLE".
A false data point is worse than a refused file, so the filed text is kept:
every '&' that does not start one of XML's predefined or numeric entities
is rewritten to '&amp;' in a sibling copy, and the repair is logged.

Approaches considered: a strict parse with a recover fallback (rows already
streamed before the error would be yielded twice), or rejecting the file
(loses the whole filing over one character). Repairing the one ambiguity
whose meaning is certain keeps the record and the precision.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

BARE_AMP = re.compile(rb"&(?!(?:amp|lt|gt|quot|apos|#[0-9]+|#x[0-9a-fA-F]+);)")
_ENTITY_MAX = 12          # longer than any entity this regex accepts ("&#x10FFFF;" is 10)


def repaired(path: Path, *, chunk_size: int = 1 << 20) -> Path:
    """Return `path` if it has no bare '&'; otherwise a repaired sibling copy.
    Streams in chunks: a trailing '&' is held back until the bytes that decide
    whether it starts an entity have been read."""
    path = Path(path)
    out = path.with_name(path.name + ".repaired.xml")
    fixed = 0
    with open(path, "rb") as src, open(out, "wb") as dst:
        carry = b""
        while True:
            chunk = src.read(chunk_size)
            buf = carry + chunk
            if chunk:
                cut = buf.rfind(b"&", max(0, len(buf) - _ENTITY_MAX))
                carry = buf[cut:] if cut != -1 else b""
                buf = buf[:cut] if cut != -1 else buf
            else:
                carry = b""
            buf, n = BARE_AMP.subn(b"&amp;", buf)
            fixed += n
            dst.write(buf)
            if not chunk:
                break
    if not fixed:
        out.unlink()
        return path
    logger.warning("%s: repaired %d bare '&' (unescaped ampersand) before parsing",
                   path, fixed)
    return out
