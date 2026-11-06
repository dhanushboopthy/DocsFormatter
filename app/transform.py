"""Apply a rulebook to an input docx and write the output docx. (Decision D6)

Template-package approach (docs/DESIGN.md section 5.2):
  - copy header/footer/media/styles/numbering/theme/settings/fontTable/content-types verbatim
    from the skin;
  - replace Level / Subject / Week at PARAGRAPH level (Word splits text across runs) in the
    default header and footer only;
  - generate a new word/document.xml from the input content + rulebook rules;
  - keep the skin's sectPr (header/footer references) untouched;
  - do not carry over the input's embedded fonts.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FormValues:
    level: str    # K, A, B, C or D
    subject: str  # ELA (header shows "English" per the sample)
    week: int


@dataclass
class TransformResult:
    output_path: Path
    applied_edits: list[str]  # allowed-edit rule ids that changed content shape; used by validate_out


def apply_header_footer(skin_parts: dict[str, bytes], form: FormValues) -> dict[str, bytes]:
    raise NotImplementedError


def build_body(input_docx: Path, rulebook: dict) -> tuple[bytes, list[str]]:
    """Return (document.xml bytes, applied allowed-edit ids)."""
    raise NotImplementedError


def transform(input_docx: Path, rulebook: dict, form: FormValues, skin: Path, dest: Path) -> TransformResult:
    raise NotImplementedError
