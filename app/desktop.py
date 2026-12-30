"""The app as a program for one person on one computer: `python -m app.desktop`, and the Windows program made of it.

It is the same server and the same pages as the website, without accounts: only this computer can reach it, and
everything stays in one folder. The pages open in a window of their own, and closing that ends the program.

Beside the Windows program lies template.docx, the client's house style. It is not built in (deploy/windows).
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import TextIO

NAME = "Document Formatter"
WINDOWS = os.name == "nt"
FROZEN = getattr(sys, "frozen", False)
BUILT_IN = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))  # what was built into the program
AT_ONCE_S = 5  # a window that is gone this soon was never there


def _own_folder() -> Path:
    base = os.environ.get("LOCALAPPDATA") if WINDOWS else os.environ.get("XDG_DATA_HOME")
    return Path(base or Path.home() / ".local" / "share") / NAME


def _template(folder: Path) -> Path | None:
    beside = Path(sys.executable).parent / "template.docx" if FROZEN else BUILT_IN / "skin" / "template.docx"
    return next((p for p in (beside, folder / "template.docx") if p.is_file()), None)


def _tell(message: str) -> None:
    """In a box on Windows, where the program has no text window. Waits until it is closed."""
    if WINDOWS:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, NAME, 0)
    else:
        print(message, file=sys.stderr)


def _only_one(folder: Path) -> TextIO | None:
    """A lock that is held until the program ends. None if it runs already: two would undo each other's work."""
    lock = open(folder / "running.lock", "a+")
    try:
        if WINDOWS:
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


def _prepare(folder: Path, template: Path) -> None:
    """Before the app is imported: it reads its settings then. Others can be set in a file .env in the folder."""
    if not (folder / "rulebooks").exists():
        (folder / "rulebooks").mkdir()
        for layout in (BUILT_IN / "rulebooks").glob("ela_prefix_spelling.v1.json"):
            shutil.copy(layout, folder / "rulebooks")
    os.environ.update(JOBS_DIR=str(folder / "documents" / "jobs"), RULEBOOKS_DIR=str(folder / "rulebooks"),
                      SKIN_PATH=str(template), SIGN_IN="0")
    os.chdir(folder)


def _browsers() -> list[str]:
    """Browsers that can show a page in a window without address bar. Edge is part of Windows."""
    if not WINDOWS:
        return [b for b in map(shutil.which, ("microsoft-edge", "google-chrome", "chromium")) if b]
    roots = [os.environ[name] for name in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA") if os.environ.get(name)]
    programs = (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe")
    return [str(p) for program in programs for root in roots if (p := Path(root) / program).is_file()]


def _show(url: str, folder: Path) -> None:
    """Open the window and wait until it is closed."""
    for browser in _browsers()[:1]:
        opened = time.monotonic()
        subprocess.run([browser, f"--app={url}", f"--user-data-dir={folder / 'window'}", "--no-first-run",
                        "--no-default-browser-check", "--disable-background-mode"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if time.monotonic() - opened > AT_ONCE_S:
            return
    webbrowser.open(url)
    if WINDOWS:
        _tell(f"{NAME} is open in your browser.\n\nClose this box when you have finished.")
    else:
        print(f"{NAME}: {url}\nPress Ctrl+C to end it.")
        threading.Event().wait()


def _serve(port: int):
    """Start the server. Returns it, its thread and its address."""
    import uvicorn
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    from app.main import app

    listening = socket.socket()
    listening.bind(("127.0.0.1", port))
    # There is no sign-in, so another website must not get here under a name of its own that leads to this computer.
    guarded = TrustedHostMiddleware(app, allowed_hosts=["127.0.0.1"])
    server = uvicorn.Server(uvicorn.Config(guarded, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listening]})
    thread.start()
    while not server.started and thread.is_alive():
        time.sleep(0.02)
    return server, thread, f"http://127.0.0.1:{listening.getsockname()[1]}/"


def main(arguments: list[str]) -> int:
    # Nothing of the app is imported before `_prepare`, or it would have read its settings already.
    if arguments[:1] == ["--word-to-pdf"]:  # started by ourselves: word.HELPER in app/page_maker/word.py
        from app.page_maker import word

        return word.main(*arguments[1:])

    parser = argparse.ArgumentParser(prog=NAME)
    parser.add_argument("--folder", type=Path, default=_own_folder(), help="where documents and layouts are kept")
    parser.add_argument("--port", type=int, default=0, help="default: any that is free")
    parser.add_argument("--no-window", action="store_true", help="for tests: only the server, until it is ended")
    given = parser.parse_args(arguments)
    folder = given.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)

    tell = (lambda message: print(message, file=sys.stderr)) if given.no_window else _tell
    lock, address = _only_one(folder), folder / "address.txt"
    if lock is None:
        if address.exists():
            _show_again(address.read_text(), folder)
        return 0
    try:
        if sys.stderr is None:  # the Windows program has no text window
            sys.stdout = sys.stderr = open(folder / "log.txt", "w", encoding="utf-8", buffering=1)
        if (template := _template(folder)) is None:
            tell("The template of the house style is missing.\n\nPut template.docx in the same folder as this program, "
                 "and start it again.")
            return 1
        _prepare(folder, template)
        from app import page_maker

        if page_maker.program() is None:
            tell(f"{NAME} needs Microsoft Word or LibreOffice to make the pages.\n\nPlease install one of them, and "
                 "start this program again.")
            return 1
        server, thread, url = _serve(given.port)
        if not server.started:
            tell(f"{NAME} could not start. Please try again.")
            return 1
        address.write_text(url)
        try:
            if given.no_window:
                thread.join()
            else:
                _show(url, folder)
        except KeyboardInterrupt:
            pass
        finally:
            address.unlink(missing_ok=True)
            server.should_exit = True
            thread.join()
        return 0
    finally:
        lock.close()


def _show_again(url: str, folder: Path) -> None:
    """The program was started a second time: one more window of the one that runs."""
    if browsers := _browsers():
        subprocess.Popen([browsers[0], f"--app={url}", f"--user-data-dir={folder / 'window'}"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(url)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
