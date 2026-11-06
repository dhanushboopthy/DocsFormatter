"""Input validation. Checks listed in docs/DESIGN.md section 7."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class InputReport:
    ok: bool = True
    errors: list[str] = field(default_factory=list)  # plain-language, shown to the user
    warnings: list[str] = field(default_factory=list)
    dropped_external_links: int = 0


def validate_input(path: Path) -> InputReport:
    """Run all input checks.

    TODO (in order):
      1. extension + size
      2. open_package (zip integrity, zip bomb caps)
      3. required parts: [Content_Types].xml, _rels/.rels, word/document.xml
      4. all XML parts parse
      5. encrypted package, macros (vbaProject.bin / macro content type)
      6. external relationships (record, do not follow)
      7. non-empty body
    """
    raise NotImplementedError
