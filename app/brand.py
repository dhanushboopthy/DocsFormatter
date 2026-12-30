"""The client's own logo and watermark, read from the template (settings.skin_path), for the app's pages.

They are client data: they are not in git, and a server with another template shows another logo.
"""

from __future__ import annotations

import posixpath
import re
from functools import lru_cache
from pathlib import Path

from lxml import etree

from app.config import settings
from app.docx_parts import R_NS, read_parts
from app.watermark import XPATH_NS, find_watermarks, image_info

KINDS = ("logo", "watermark")
_HEADER = re.compile(r"word/header\d*\.xml")


def picture(kind: str) -> tuple[bytes, str] | None:
    """The picture and its type, or None when the template has none that a browser can show."""
    path = Path(settings.skin_path)
    try:
        return _find(path, path.stat().st_mtime_ns)[kind]
    except (OSError, ValueError, KeyError, etree.XMLSyntaxError):
        return None


@lru_cache(maxsize=2)
def _find(path: Path, _changed: int) -> dict[str, tuple[bytes, str] | None]:
    parts, found = read_parts(path), dict.fromkeys(KINDS)
    for name in sorted(n for n in parts if _HEADER.fullmatch(n)):
        header = etree.fromstring(parts[name])
        targets = {}
        if rels := parts.get(f"word/_rels/{posixpath.basename(name)}.rels"):
            targets = {r.get("Id"): r.get("Target", "") for r in etree.fromstring(rels)}
        marks = [e for mark in find_watermarks(header) for e in mark.iter()]
        for image in header.xpath(".//a:blip | .//v:imagedata", namespaces=XPATH_NS):
            kind = "watermark" if image in marks else "logo"
            target = targets.get(image.get(f"{{{R_NS}}}embed") or image.get(f"{{{R_NS}}}id"), "")
            data = parts.get(posixpath.normpath(f"word/{target}"))
            if found[kind] is None and data:
                try:
                    found[kind] = data, image_info(data).content_type
                except ValueError:  # a drawing format that browsers do not know, such as EMF
                    pass
    return found
