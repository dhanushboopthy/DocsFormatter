"""Output validation. Checks listed in docs/DESIGN.md section 8. (Decision D2)"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class OutputReport:
    ok: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing_text: list[str] = field(default_factory=list)  # Old text neither present nor covered by an allowed edit
    old_pages: int | None = None
    new_pages: int | None = None          # LibreOffice count: approximate
    page_reduction: float | None = None


def convert_to_pdf(docx: Path, out_dir: Path, timeout_s: int) -> Path:
    """soffice --headless with a per-job -env:UserInstallation profile; kill the process group on timeout."""
    raise NotImplementedError


def count_pdf_pages(pdf: Path) -> int:
    raise NotImplementedError


def validate_output(input_docx: Path, output_docx: Path, applied_edits: list[str], rulebook: dict,
                    form: dict, work_dir: Path) -> OutputReport:
    """TODO: package integrity, header/footer + watermark present, content rules (D2),
    tables/images/rels, LibreOffice opens, page saving (warn below target), form values once."""
    raise NotImplementedError
