# Makes the Windows program: pyinstaller deploy/windows/document-formatter.spec
# The result is the folder "dist/Document Formatter". See docs/WINDOWS.md. It holds no client data: template.docx is put
# beside the program afterwards, by hand.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).parent.parent
NAME = "Document Formatter"

found = Analysis(
    [str(ROOT / "app" / "desktop.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "app" / "static"), "app/static"),
           (str(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json"), "rulebooks"),
           *collect_data_files("pypdfium2"), *collect_data_files("pypdfium2_raw")],
    binaries=collect_dynamic_libs("pypdfium2_raw"),
    excludes=["pytest", "playwright", "tkinter"],
)
program = EXE(PYZ(found.pure), found.scripts, exclude_binaries=True, name=NAME, console=False)
COLLECT(program, found.binaries, found.datas, name=NAME)
