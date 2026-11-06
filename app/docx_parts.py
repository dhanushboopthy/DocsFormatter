"""Open a .docx package safely and expose its parts.

Shared by validate_in, fingerprint, transform and validate_out so they cannot drift apart.
Keep this small: it opens a package and reads/writes parts. No options, no business rules.

Safety requirements (see docs/DESIGN.md section 7 and 11):
- Cap entry count, per-entry and total uncompressed size, and compression ratio (zip bomb).
- Parse XML only with defusedxml / lxml with resolve_entities=False, no_network=True (XXE).
- Never extract to disk by entry name without normalising it (zip-slip).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"w": W_NS, "r": R_NS}


class DocxError(Exception):
    """The package is unreadable or unsafe. The message is safe to show to a user."""


@dataclass
class Package:
    path: Path
    names: list[str] = field(default_factory=list)

    def read(self, name: str) -> bytes:
        raise NotImplementedError

    def xml(self, name: str) -> etree._ElementTree:
        raise NotImplementedError


def open_package(path: Path, *, max_entries: int, max_uncompressed_mb: int) -> Package:
    """Open and sanity-check the zip. Raises DocxError."""
    raise NotImplementedError


def write_package(parts: dict[str, bytes], dest: Path) -> None:
    """Write a new .docx from a name -> bytes mapping. [Content_Types].xml first."""
    raise NotImplementedError
