"""Input validation: is this a usable, uncorrupted Word file?"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.docx_parts import NS, DocxError, open_package

REQUIRED = ["[Content_Types].xml", "_rels/.rels", "word/document.xml"]


@dataclass
class InputReport:
    ok: bool = True
    errors: list[str] = field(default_factory=list)  # plain-language, shown to the user
    warnings: list[str] = field(default_factory=list)
    external_links: list[str] = field(default_factory=list)  # recorded, never followed


def _fail(report: InputReport, msg: str) -> InputReport:
    report.ok = False
    report.errors.append(msg)
    return report


def validate_input(path: Path) -> InputReport:
    report = InputReport()
    path = Path(path)

    if path.suffix.lower() != ".docx":
        return _fail(report, "Please upload a Word file with the .docx extension.")

    try:
        pkg = open_package(path)
    except DocxError as e:
        return _fail(report, str(e))

    try:
        for part in REQUIRED:
            if part not in pkg.names:
                return _fail(report, f"The file is missing {part}, so it is not a complete Word document.")

        if "word/vbaProject.bin" in pkg.names:
            return _fail(report, "This file contains macros. Save it as a macro-free .docx and upload again.")

        try:
            for name in pkg.names:
                if name.endswith((".xml", ".rels")):
                    pkg.xml(name)
            doc = pkg.xml("word/document.xml")
        except DocxError as e:
            return _fail(report, str(e))

        if not doc.xpath("//w:body//w:t[normalize-space()] | //w:body//w:drawing", namespaces=NS):
            return _fail(report, "The document looks empty: there is no text or image in the body.")

        for name in pkg.names:
            if name.endswith(".rels"):
                for rel in pkg.xml(name):
                    if rel.get("TargetMode") == "External":
                        report.external_links.append(rel.get("Target", ""))
        return report
    finally:
        pkg.close()
