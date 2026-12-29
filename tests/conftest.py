import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
OLD_SAMPLE = ROOT / "ELA Grade 4 Week 1 Old.docx"
NEW_SAMPLE = ROOT / "#Week1_LevelD_ELA New.docx"

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)
ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
)


def body_xml(text: str = "Hello") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>'
    )


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No test touches the real var/ folder. Sign-in is off except in the tests about accounts, and
    password hashing, slow on purpose, is made quick."""
    from app import accounts
    from app.config import settings

    monkeypatch.setattr(accounts, "SCRYPT", {"n": 2, "r": 8, "p": 1})
    monkeypatch.setattr(settings, "jobs_dir", tmp_path / "var" / "jobs")
    monkeypatch.setattr(settings, "sign_in", False)


@pytest.fixture
def make_docx(tmp_path):
    """Build a small .docx. `parts` replaces/adds/removes (None) entries by name."""

    def _make(name: str = "t.docx", parts: dict[str, bytes | str | None] | None = None) -> Path:
        base: dict[str, bytes | str] = {
            "[Content_Types].xml": CONTENT_TYPES,
            "_rels/.rels": ROOT_RELS,
            "word/document.xml": body_xml(),
        }
        for k, v in (parts or {}).items():
            if v is None:
                base.pop(k, None)
            else:
                base[k] = v
        path = tmp_path / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for k, v in base.items():
                z.writestr(k, v)
        return path

    return _make


@pytest.fixture
def committed_rulebook() -> dict:
    """A fresh deep copy of the hand-written Example 1 rulebook, safe to mutate in a test."""
    import copy
    import json

    path = ROOT / "rulebooks" / "ela_prefix_spelling.v1.json"
    return copy.deepcopy(json.loads(path.read_text()))


SKIN = ROOT / "skin" / "template.docx"


@pytest.fixture(scope="session")
def skin_path() -> Path:
    if not SKIN.exists():
        pytest.skip("skin/template.docx not present")
    return SKIN


@pytest.fixture
def skin_parts(skin_path) -> dict[str, bytes]:
    from app.docx_parts import read_parts

    return read_parts(skin_path)


@pytest.fixture(scope="session")
def old_sample() -> Path:
    if not OLD_SAMPLE.exists():
        pytest.skip("sample Old.docx not present")
    return OLD_SAMPLE


@pytest.fixture(scope="session")
def new_sample() -> Path:
    if not NEW_SAMPLE.exists():
        pytest.skip("sample New.docx not present")
    return NEW_SAMPLE
