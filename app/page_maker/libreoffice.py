"""PDFs made by LibreOffice, without its window. Each run has its own profile, so several can run side by side."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import resource  # not on Windows
except ImportError:
    resource = None

from app.config import settings
from app.page_maker.programs import WINDOWS, PageError, end, start

NAME = "LibreOffice"


def _setting(path: str, name: str, value: str) -> str:
    return (f'<item oor:path="/org.openoffice.{path}"><prop oor:name="{name}" oor:op="fuse">'
            f"<value>{value}</value></prop></item>")


# An uploaded file may link to pictures or text elsewhere. LibreOffice must not fetch them: the address could be
# inside our own network. Links are blocked, and should one get through, it goes to a proxy that is not there.
PROFILE = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
    'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    + _setting("Office.Common/Security/Scripting", "BlockUntrustedRefererLinks", "true")
    + _setting("Office.Common/Security/Scripting", "DisableActiveContent", "true")
    + _setting("Office.Common/Security/Scripting", "MacroSecurityLevel", "3")
    + _setting("Inet/Settings", "ooInetProxyType", "2")
    + "".join(_setting("Inet/Settings", f"ooInet{kind}ProxyName", "127.0.0.1")
              + _setting("Inet/Settings", f"ooInet{kind}ProxyPort", "9") for kind in ("HTTP", "HTTPS"))
    + _setting("Inet/Settings", "ooInetNoProxy", "")
    + "</oor:items>\n"
)


def _places() -> list[str | None]:
    """Where it can be: as set, in the folder "libreoffice" beside our own program, on PATH, or where its Windows
    installer puts it, which is not on PATH."""
    places = [settings.libreoffice_path or None]
    if getattr(sys, "frozen", False):
        places.append(str(Path(sys.executable).parent / "libreoffice" / "program" / "soffice.exe"))
    places.append(shutil.which("soffice"))
    if WINDOWS:
        places += [str(Path(os.environ[name]) / "LibreOffice" / "program" / "soffice.exe")
                   for name in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(name)]
    return places


def _program() -> str | None:
    return next((p for p in _places() if p and Path(p).is_file()), None)


def found() -> bool:
    return _program() is not None


def convert(docx: Path, pdf: Path, timeout_s: float) -> None:
    profile = pdf.parent / "lo_profile"
    (profile / "user").mkdir(parents=True, exist_ok=True)
    (profile / "user" / "registrymodifications.xcu").write_text(PROFILE)
    process = start([_program(), "--headless", "--norestore", f"-env:UserInstallation={profile.as_uri()}",
                     "--convert-to", "pdf", "--outdir", str(pdf.parent), str(docx)])
    if settings.lo_memory_mb and hasattr(resource, "prlimit"):  # Linux; passed on to the processes it starts
        limit = settings.lo_memory_mb * 1024 * 1024
        try:
            resource.prlimit(process.pid, resource.RLIMIT_DATA, (limit, limit))
        except (ProcessLookupError, PermissionError):
            pass  # already finished, or not allowed here: the time limit still applies
    try:
        process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        end(process)
        raise PageError(f"{NAME} timed out after {timeout_s:g}s while opening the file")
