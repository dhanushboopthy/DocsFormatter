"""The app is made of independent parts, so that it can become a website, a container or a program for Windows.

This is the list of which file belongs to which part, and which other parts it may use. A file that is in no part, or
that reaches into a part it should not know, fails here. See "The parts" in docs/DESIGN.md.
"""

import ast
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent / "app"

PARTS = {
    "base": {"config", "files"},
    # Word files: reads, plans, converts and checks them.
    "engine": {
        "docx_parts", "relationships", "styles", "numbering", "links", "notes", "pictures", "tables", "watermark", "edits", "roles",
        "fingerprint", "features", "rulebook_schema", "transform", "describe", "planner", "ai_client", "validate_in",
        "validate_out", "brand",
    },
    # Another program that makes PDFs, and pictures of their pages.
    "page maker": {"page_maker"},
    # What is kept: jobs, layouts, people, history, backups.
    "storage": {
        "db", "jobs", "json_store", "rulebook_store", "layout_names", "history", "audit", "accounts", "weeks", "subjects",
        "batches", "backup",
    },
    # One document from upload to approval, using the three above.
    "work": {"pipeline", "worker", "pages", "packets", "header"},
    "server": {"main", "security", "account_routes", "report_page", "health", "logs"},
    "desktop": {"desktop"},
}
MAY_USE = {
    "base": set(),
    "engine": {"base"},
    "page maker": {"base"},
    "storage": {"base", "engine"},  # a layout is checked before it is saved
    "work": {"base", "engine", "page maker", "storage"},
    "server": {"base", "engine", "page maker", "storage", "work"},
    "desktop": {"base", "page maker", "server"},
}
# Libraries that belong to one part only: with another database or web server, only that part changes.
ONLY_IN = {"fastapi": {"server"}, "starlette": {"server", "desktop"}, "uvicorn": {"desktop"}, "pypdfium2": {"page maker"},
           "win32com": {"page maker"}}
PART_OF = {name: part for part, names in PARTS.items() for name in names}


def files() -> list[tuple[str, Path]]:
    return [(p.relative_to(APP).parts[0].removesuffix(".py"), p) for p in sorted(APP.rglob("*.py")) if p != APP / "__init__.py"]


def imports(path: Path) -> set[str]:
    """Everything a file imports, wherever in the file: "app.jobs", "fastapi"."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found |= {f"app.{a.name}" for a in node.names} if node.module == "app" else {node.module}
    return found


def test_every_file_belongs_to_one_part():
    assert {name for name, _ in files()} == set(PART_OF)
    assert sum(len(names) for names in PARTS.values()) == len(PART_OF)


@pytest.mark.parametrize("name, path", files(), ids=lambda v: v if isinstance(v, str) else v.name)
def test_a_part_uses_only_the_parts_it_may_know(name, path):
    part = PART_OF[name]
    for used in imports(path):
        top, _, rest = used.partition(".")
        if top == "app":
            other = PART_OF[rest.split(".")[0]]
            assert other == part or other in MAY_USE[part], f"{part} ({path.name}) may not use {other} ({used})"
        elif top in ONLY_IN:
            assert part in ONLY_IN[top], f"{top} is not for {part} ({path.name})"


def test_database_commands_are_only_in_storage():
    for name, path in files():
        assert PART_OF[name] == "storage" or ".execute(" not in path.read_text(encoding="utf-8"), path.name


@pytest.mark.parametrize("module, not_loaded", [
    ("app.transform", ("fastapi", "sqlite3", "app.db", "app.page_maker")),
    ("app.page_maker", ("fastapi", "sqlite3", "lxml", "app.jobs")),
    ("app.worker", ("fastapi", "starlette")),
])
def test_a_part_really_loads_without_the_others(module, not_loaded):
    """In a new Python, where nothing else has loaded them already."""
    import subprocess

    code = f"import sys, {module}; print([m for m in {not_loaded!r} if m in sys.modules])"
    run = subprocess.run([sys.executable, "-c", code], cwd=APP.parent, capture_output=True, text=True, check=True)
    assert run.stdout.strip() == "[]"
