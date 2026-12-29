"""Start the app for a client demo from clean data: python scripts/run_demo.py [port]

Every start gets a new temporary folder with only the hand-written rulebook in it, so the "new layout"
part of docs/DEMO.md always shows the review step. Your own rulebooks/ and var/ are not used or changed.
The folder is deleted when the server stops. Other settings still come from .env.
"""

import os
import shutil
import signal
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    # Closing the terminal or a plain kill would end Python before the folder is deleted; exit normally instead.
    # A closed terminal is passed on as a plain kill, which the running server answers by stopping in good order.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    if hasattr(signal, "SIGHUP"):  # not on Windows
        signal.signal(signal.SIGHUP, lambda *_: signal.raise_signal(signal.SIGTERM))
    with tempfile.TemporaryDirectory(prefix="ela-demo-") as folder:
        rulebooks = Path(folder) / "rulebooks"
        rulebooks.mkdir()
        shutil.copy(ROOT / "rulebooks" / "ela_prefix_spelling.v1.json", rulebooks)
        # Set before the app is imported: environment variables win over .env.
        os.environ["RULEBOOKS_DIR"] = str(rulebooks)
        os.environ["JOBS_DIR"] = str(Path(folder) / "data" / "jobs")
        os.environ["SIGN_IN"] = "0"  # only this computer can reach the demo
        os.chdir(ROOT)
        sys.path.insert(0, str(ROOT))

        import uvicorn

        from app.main import app

        print(f"Demo with clean data: http://127.0.0.1:{port}")
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
