"""Open a .docx package and expose its parts.

Shared by validate_in, fingerprint, transform and validate_out.
POC level: no zip-bomb / XXE / zip-slip hardening (see docs/POC_BLOCKERS.md known limitations).
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"w": W_NS, "r": R_NS}

OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")


class DocxError(Exception):
    """The package is unreadable. The message is safe to show to a user."""


@dataclass
class Package:
    path: Path
    names: list[str] = field(default_factory=list)
    _zip: zipfile.ZipFile | None = None

    def read(self, name: str) -> bytes:
        return self._zip.read(name)

    def xml(self, name: str) -> etree._Element:
        """Parse a part. Raises DocxError (names the part) if it is not well-formed."""
        try:
            return etree.fromstring(self.read(name))
        except (etree.XMLSyntaxError, KeyError) as e:
            raise DocxError(f"The file is damaged: {name} cannot be read ({e}).") from e

    def close(self) -> None:
        if self._zip:
            self._zip.close()


def open_package(path: Path) -> Package:
    """Open the zip. Raises DocxError with a plain-language message."""
    with open(path, "rb") as f:
        head = f.read(8)
    if head == OLE_MAGIC:
        raise DocxError("This file is password-protected. Remove the password and upload it again.")
    try:
        z = zipfile.ZipFile(path)
        bad = z.testzip()
    except (zipfile.BadZipFile, OSError):
        raise DocxError("This is not a valid Word file (.docx). It may be corrupted or incomplete.")
    if bad:
        z.close()
        raise DocxError(f"The file is damaged: {bad} is corrupted.")
    return Package(path=Path(path), names=z.namelist(), _zip=z)


def read_parts(path: Path) -> dict[str, bytes]:
    """Read every part of a package into a name -> bytes mapping (for copying and editing)."""
    pkg = open_package(path)
    try:
        return {name: pkg.read(name) for name in pkg.names}
    finally:
        pkg.close()


def write_package(parts: dict[str, bytes], dest: Path) -> None:
    """Write a new .docx from a name -> bytes mapping. [Content_Types].xml first."""
    order = sorted(parts, key=lambda n: (n != "[Content_Types].xml", n != "_rels/.rels", n))
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for n in order:
            z.writestr(n, parts[n])
