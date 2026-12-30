import os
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


def pytest_sessionfinish(session, exitstatus):
    """With NO_SKIPS=1, as on GitHub, a skipped test counts as failed: a green tick must mean that it all ran."""
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if os.environ.get("NO_SKIPS") != "1" or exitstatus != 0 or reporter is None:
        return
    # One test finds out by itself that it can prove nothing with some versions of LibreOffice.
    skipped = [r for r in reporter.stats.get("skipped", []) if "nothing is proven" not in str(r.longrepr)]
    if skipped:
        reporter.write_line(f"\n{len(skipped)} test(s) were skipped, which NO_SKIPS does not allow.", red=True)
        session.exitstatus = 1


def body_xml(text: str = "Hello") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>'
    )


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No test touches the real var/ folder. Sign-in is off except in the tests about accounts, and
    password hashing, slow on purpose, is made quick. Work is done inside the request, except in the
    browser tests and test_worker.py."""
    from app import accounts, ai_client, worker
    from app.config import settings

    monkeypatch.setattr(worker, "inline", True)
    monkeypatch.setattr(ai_client, "RETRY_AFTER_S", 0)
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


def _made_up(file: Path) -> bool:
    """The client's files are not in git: without them, or with MADE_FILES=1, made-up ones are used."""
    return os.environ.get("MADE_FILES") == "1" or not file.exists()


@pytest.fixture(scope="session")
def skin_path(tmp_path_factory) -> Path:
    if _made_up(SKIN):
        import made_files

        return made_files.make_template(tmp_path_factory.mktemp("made") / "template.docx")
    return SKIN


@pytest.fixture
def skin_parts(skin_path) -> dict[str, bytes]:
    from app.docx_parts import read_parts

    return read_parts(skin_path)


@pytest.fixture
def paged(monkeypatch):
    """Page checks are on, with a stand-in for LibreOffice: 3 pages before, 2 after. `paged.runs` lists what it
    was asked to convert."""
    from types import SimpleNamespace

    from builders import pdf

    from app import validate_out
    from app.config import settings

    state = SimpleNamespace(runs=[], before=3, after=2)

    def convert(docx, out_dir, timeout_s):
        side = "before" if out_dir.name == "old" else "after"
        state.runs.append(side)
        out_dir.mkdir(parents=True, exist_ok=True)
        made = out_dir / f"{docx.stem}.pdf"
        made.write_bytes(pdf(*(f"{side} {n + 1}" for n in range(getattr(state, side)))))
        return made

    monkeypatch.setattr(settings, "check_pages", True)
    monkeypatch.setattr(validate_out, "convert_to_pdf", convert)
    return state


# ---- browser tests: the real app on a free port, one browser, a page -------------------------------

@pytest.fixture
def server(tmp_path, skin_path, monkeypatch):
    import shutil
    import socket
    import threading
    import time

    import uvicorn

    from app import worker
    from app.config import settings
    from app.main import app

    monkeypatch.setattr(worker, "inline", False)  # the real line, as on a server
    rb_dir = tmp_path / "rulebooks"
    rb_dir.mkdir()
    shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", rb_dir)
    monkeypatch.setattr(settings, "rulebooks_dir", rb_dir)
    monkeypatch.setattr(settings, "skin_path", skin_path)
    monkeypatch.setattr(settings, "check_pages", False)
    monkeypatch.setattr(settings, "ai_mock", True)

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not srv.started and time.time() < deadline:
        time.sleep(0.02)
    assert srv.started, "server did not start"
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(5)


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        yield b
        b.close()


@pytest.fixture
def page(browser, server):
    context = browser.new_context(accept_downloads=True)
    pg = context.new_page()
    pg.goto(server)
    yield pg
    context.close()


@pytest.fixture(scope="session")
def old_sample(tmp_path_factory) -> Path:
    if _made_up(OLD_SAMPLE):
        import made_files

        return made_files.make_packet(tmp_path_factory.mktemp("made") / made_files.PACKET_NAME)
    return OLD_SAMPLE


@pytest.fixture(scope="session")
def new_sample() -> Path:
    if not NEW_SAMPLE.exists():
        pytest.skip("sample New.docx not present")
    return NEW_SAMPLE
