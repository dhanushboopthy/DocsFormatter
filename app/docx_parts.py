"""Open a .docx package and expose its parts.

Shared by validate_in, fingerprint, transform and validate_out.
Uploads are untrusted: the unpacked size and entry count are limited, and XML entities and DOCTYPEs are
refused. Parts are only ever read into memory, never extracted to disk, so entry names cannot escape.
"""

from __future__ import annotations

import posixpath
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from app.config import settings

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
        # ZipFile.read would unpack the whole stream, however small the entry says it is; asking for an
        # exact size stops there, so an entry cannot get past the limits checked in open_package.
        with self._zip.open(name) as f:
            return f.read(self._zip.getinfo(name).file_size)

    def xml(self, name: str) -> etree._Element:
        """Parse a part. Raises DocxError (names the part) if it is not well-formed."""
        try:
            root = etree.fromstring(self.read(name), etree.XMLParser(resolve_entities=False, no_network=True))
        except (etree.XMLSyntaxError, KeyError) as e:
            raise DocxError(f"The file is damaged: {name} cannot be read ({e}).") from e
        if root.getroottree().docinfo.doctype:  # Word never writes one; it is how XML entity attacks start
            raise DocxError(f"The file is not a normal Word document: {name} contains a DOCTYPE.")
        return root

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
        # Checked before anything is unpacked. XML has its own, lower limit: parsed, it takes about
        # 30 times its size in memory.
        entries = z.infolist()
        xml_size = sum(e.file_size for e in entries if e.filename.endswith((".xml", ".rels")))
        if (len(entries) > settings.max_zip_entries
                or sum(e.file_size for e in entries) > settings.max_uncompressed_mb * 1024 * 1024
                or xml_size > settings.max_xml_mb * 1024 * 1024):
            z.close()
            raise DocxError("This Word file is too large or complex to process.")
        if any(e.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for e in entries):
            z.close()
            raise zipfile.BadZipFile("a compression method Word does not use")
        bad = z.testzip()
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError):
        raise DocxError("This is not a valid Word file (.docx). It may be corrupted or incomplete.")
    if bad:
        z.close()
        raise DocxError(f"The file is damaged: {bad} is corrupted.")
    return Package(path=Path(path), names=z.namelist(), _zip=z)


def target_part(folder: str, target: str) -> str:
    """The part a relationship points to; `folder` is that of the part it belongs to."""
    return target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))


_SHOWS = ("w:drawing", "w:pict", "w:object", "w:sym", "m:oMath")


def shows_something(p: etree._Element) -> bool:
    """True for a paragraph without text that is still seen on the page: a drawing, symbol or formula, or a line
    to write on, made with underlined spaces, a tab leader or a border."""
    ns = {**NS, "m": "http://schemas.openxmlformats.org/officeDocument/2006/math"}
    if any(p.find(f".//{tag}", ns) is not None for tag in _SHOWS) or p.find("w:pPr/w:pBdr/*", NS) is not None:
        return True
    underlined = p.xpath(".//w:r[w:rPr/w:u[not(@w:val='none')]][w:tab or w:t[string-length(.) > 0]]", namespaces=NS)
    return bool(underlined) or (has_leader(p) and p.find(".//w:r/w:tab", NS) is not None)


def has_leader(p: etree._Element) -> bool:
    """The paragraph has a tab stop that draws dots or a line."""
    return bool(p.xpath("w:pPr/w:tabs/w:tab[@w:leader and not(@w:leader='none')]", namespaces=NS))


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
