"""The app as a program for one person on one computer: `python -m app.desktop`, and the Windows program made of it.

It is the same server and the same pages as the website, without accounts: only this computer can reach it, and
everything stays in one folder. The pages open in a window of their own, and closing that ends the program.

Beside the Windows program lies template.docx, the client's house style. It is not built in (deploy/windows).
"""

from __future__ import annotations

import argparse
import logging
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import TextIO

from app import files  # the only part that reads no settings: for all others see `main`

log = logging.getLogger(__name__)
NAME = "Document Formatter"
WINDOWS = os.name == "nt"
FROZEN = getattr(sys, "frozen", False)
BUILT_IN = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))  # what was built into the program
AT_ONCE_S = 5  # a window that is gone this soon was never there
PATIENCE_S = 10  # for one that was closed just now
_lock: TextIO | None = None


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


def _show(door: Door, folder: Path) -> None:
    """Open the window and wait until it is closed."""
    for browser in _browsers()[:1]:
        opened = time.monotonic()
        subprocess.run([browser, f"--app={door.address()}", f"--user-data-dir={folder / 'window'}", "--no-first-run",
                        "--no-default-browser-check", "--disable-background-mode"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if time.monotonic() - opened > AT_ONCE_S:
            return
    opened = webbrowser.open(door.address())
    if WINDOWS:
        _tell(f"{NAME} is open in your browser.\n\nClose this box when you have finished.")
    else:
        print(f"{NAME} is open in your browser." if opened else f"Open {door.address()} in your browser.", "Press Ctrl+C to end it.")
        threading.Event().wait()


class Door:
    """Lets in only the windows that this program opened. There is no sign-in, but other people who are signed in to
    the same computer can reach the server too, and would see every document.

    The address of a window has a key in it, which the page swaps for a cookie. A key works once, as others may see the
    address in the list of running programs. The next one is then in address.txt, which only this person can read."""

    COOKIE = "window"

    def __init__(self, app, url: str, file: Path):
        self.app, self.url, self.file = app, url, file
        self.cookie, self.key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)

    def new_key(self) -> None:
        self.key = secrets.token_urlsafe(32)
        part = self.file.with_suffix(".part")
        part.unlink(missing_ok=True)
        part.touch(mode=0o600)
        part.write_text(self.address())
        files.replace(part, self.file)

    def address(self) -> str:
        return f"{self.url}?key={self.key}"

    async def __call__(self, scope, receive, send) -> None:
        from starlette.requests import Request
        from starlette.responses import PlainTextResponse, RedirectResponse

        answer = None
        if scope["type"] == "http" and scope["path"] != "/healthz":  # that says nothing about documents
            request = Request(scope)
            if _same(request.query_params.get("key"), self.key) and not _someone_else(scope.get("client")):
                try:
                    self.new_key()
                except OSError:  # a second window cannot be opened then, but this one can
                    log.exception("the address of the next window was not written")
                answer = RedirectResponse("/", status_code=303)
                answer.set_cookie(self.COOKIE, self.cookie, httponly=True, samesite="strict")
            elif not _same(request.cookies.get(self.COOKIE), self.cookie):
                answer = PlainTextResponse(f"Please start {NAME} to see your documents.", status_code=403)
        await (answer or self.app)(scope, receive, send)


def _same(given: str | None, right: str) -> bool:
    return secrets.compare_digest((given or "").encode(), right.encode())


def _someone_else(client: tuple[str, int] | None) -> bool:
    """Another person of this computer is at the other end. Only Linux tells, in a list of all connections. It is also
    where everyone can see how a program was started, so someone quick could use the key before the browser does."""
    try:
        lines = Path("/proc/net/tcp").read_text().splitlines()[1:]
    except OSError:
        return False
    here = f"0100007F:{client[1]:04X}" if client else ""
    return any(fields[1] == here and int(fields[7]) != os.getuid() for fields in map(str.split, lines))


def _serve(port: int, address: Path):
    """Start the server. Returns it, its thread and its door, which writes the address of the next window to `address`."""
    import uvicorn
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    from app.main import app

    listening = socket.socket()
    listening.bind(("127.0.0.1", port))
    door = Door(app, f"http://127.0.0.1:{listening.getsockname()[1]}/", address)
    # Another website must not get here under a name of its own that leads to this computer.
    guarded = TrustedHostMiddleware(door, allowed_hosts=["127.0.0.1"])
    server = uvicorn.Server(uvicorn.Config(guarded, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listening]})
    thread.start()
    while not server.started and thread.is_alive():
        time.sleep(0.02)
    return server, thread, door


def main(arguments: list[str]) -> int:
    # Nothing else of the app is imported before `_prepare`, or it would have read its settings already.
    if arguments[:1] == ["--word-to-pdf"]:  # started by ourselves: word.HELPER in app/page_maker/word.py
        from app.page_maker import word

        return word.main(*arguments[1:])

    parser = argparse.ArgumentParser(prog=NAME)
    parser.add_argument("--folder", type=Path, default=_own_folder(), help="where documents and layouts are kept")
    parser.add_argument("--port", type=int, default=0, help="default: any that is free")
    parser.add_argument("--no-window", action="store_true", help="for tests: only the server, until it is ended")
    given = parser.parse_args(arguments)
    folder = given.folder.resolve()
    ours = not folder.exists() or folder == _own_folder().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if ours:
        folder.chmod(0o700)  # not for other people at this computer (on Windows, the place itself sees to that)

    tell = (lambda message: print(message, file=sys.stderr)) if given.no_window else _tell
    global _lock  # not closed here: a document that is being converted is finished first, after this function has returned
    address, until = folder / "address.txt", time.monotonic() + PATIENCE_S
    while (_lock := _only_one(folder)) is None:
        try:
            _show_again(files.read_text(address), folder)
            return 0
        except OSError:  # not there yet, or not any more
            pass
        if time.monotonic() > until:
            tell(f"{NAME} was closed a moment ago and is still finishing a document.\n\nPlease start it again in a minute.")
            return 1
        time.sleep(0.1)  # the other one is just starting, or about to end
    files.delete(address)  # left behind when the computer was switched off: it leads nowhere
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
    server, thread, door = _serve(given.port, address)
    if not server.started:
        tell(f"{NAME} could not start. Please try again.")
        return 1
    try:
        door.new_key()
        if given.no_window:
            while thread.is_alive():  # not join(): when Ctrl+C interrupts that, the thread counts as ended
                time.sleep(0.2)
        else:
            _show(door, folder)
    except KeyboardInterrupt:
        pass
    except OSError:
        log.exception("the window could not be opened")
        tell(f"{NAME} could not start. Is the disk full? Please try again.")
        return 1
    finally:
        server.should_exit = True  # first: whatever fails here, the program must not go on without a window
        try:
            files.delete(address)
        except OSError:  # the next start does it
            log.exception("the address was not deleted")
        thread.join()
    return 0


def _show_again(url: str, folder: Path) -> None:
    """The program was started a second time: one more window of the one that runs."""
    if browsers := _browsers():
        subprocess.Popen([browsers[0], f"--app={url}", f"--user-data-dir={folder / 'window'}"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(url)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
