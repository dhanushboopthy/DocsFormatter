"""Rehearse the server setup of deploy/ on this computer, with Docker: python scripts/try_setup.py

Starts it with a made-up template, signs in over HTTPS, converts a packet, stores a backup, then throws the data
away as if the server was lost, and brings it back from the stored backup. It takes a few minutes.

Everything runs under the name "packet-try" on ports 8081 and 8444, and is deleted at the end. A real setup on the
same computer is called "packet-formatter" and is not touched.
"""

import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from try_server import convert

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
PROJECT = "packet-try"
URL = "https://localhost:8444"
EMAIL = "try@example.com"
STORE = "/root/.cache/restic/try-store"  # stands in for storage somewhere else: it outlives the data
SETTINGS = {
    "DOMAIN": "localhost", "HTTP_PORT": "127.0.0.1:8081", "HTTPS_PORT": "127.0.0.1:8444", "AI_MOCK": "1", "WORKERS": "1",
    "APP_MEMORY": "3g", "OFFSITE_BACKUP": "1", "RESTIC_REPOSITORY": STORE, "RESTIC_PASSWORD": secrets.token_urlsafe(24),
    "STORAGE_KEY_ID": "", "STORAGE_KEY": "", "OPENROUTER_API_KEY": "", "OPENROUTER_MODEL": "",
}


def compose(*args: str, show: bool = False) -> str:
    # These settings win over those in deploy/.env.
    done = subprocess.run(["docker", "compose", "-p", PROJECT, "-f", str(ROOT / "deploy" / "compose.yaml"), "--profile", "offsite", *args],
                          env={**os.environ, **SETTINGS}, text=True, stdout=None if show else subprocess.PIPE, stderr=None if show else subprocess.STDOUT)
    if done.returncode:
        sys.exit(f"docker compose {' '.join(args)} failed.\n{done.stdout or ''}")
    return done.stdout or ""


def wait(what: str, ready, seconds: int = 120) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if ready():
                return
        except httpx.HTTPError:
            pass  # not started yet
        time.sleep(2)
    sys.exit(f"Waited {seconds} seconds, but {what}.")


def browser() -> httpx.Client:
    # The certificate is made by the proxy itself here, as "localhost" cannot have a public one.
    return httpx.Client(base_url=URL, verify=False, timeout=30)


def check(right: bool, what: str) -> None:
    if not right:
        sys.exit(f"Wrong: {what}")
    print(f"  ok: {what}", flush=True)


def sign_in(client: httpx.Client, password: str) -> int:
    return client.post("/api/sign-in", json={"email": EMAIL, "password": password}).status_code


def rehearse(folder: Path) -> None:
    import made_files

    SETTINGS["SKIN_FOLDER"] = str(folder)
    made_files.make_template(folder / "template.docx")
    packet = made_files.make_packet(folder / made_files.PACKET_NAME)

    print("1. Build and start", flush=True)
    compose("up", "-d", "--build", show=True)
    with browser() as client:
        wait("the app did not answer over HTTPS", lambda: client.get("/healthz").status_code == 200)
        check("max-age" in client.get("/sign-in").headers.get("strict-transport-security", ""), "browsers are told to use HTTPS only")
        check(client.get("/api/packets").status_code == 401, "nothing is shown without signing in")
        check(httpx.get("http://localhost:8081/").status_code in (301, 308), "plain http leads to HTTPS")

        print("2. Work", flush=True)
        temporary = compose("exec", "-T", "app", "python", "-m", "app.accounts", "add", EMAIL, "Try", "--admin").split(": ")[1].split()[0]
        password = secrets.token_urlsafe(18)
        check(sign_in(client, temporary) == 200, "sign in over HTTPS")
        check(client.post("/api/password", json={"current": temporary, "new": password}).status_code == 200, "choose a password")
        print("  " + convert(client, packet), flush=True)

    print("3. Store a backup", flush=True)
    wait("no backup was stored", lambda: "offsite-ok" in compose("exec", "-T", "app", "ls", "/srv/var/backups"))
    check(True, "the first daily backup was stored by itself")
    made = compose("exec", "-T", "app", "python", "-m", "app.backup").split("Backup made: ")[1].split()[0]
    compose("run", "--rm", "--entrypoint", "restic", "offsite", "backup", "--retry-lock", "2m", "--host", "packet-formatter", "/srv/var/backups")
    check(True, "one with the new account is stored too")

    print("4. Lose the server, and bring it back", flush=True)
    compose("down")
    subprocess.run(["docker", "volume", "rm", f"{PROJECT}_data", f"{PROJECT}_rulebooks"], check=True, stdout=subprocess.DEVNULL)
    compose("up", "-d", "app", "proxy")
    with browser() as client:
        wait("the empty app did not answer", lambda: client.get("/healthz").status_code == 200)
        check(sign_in(client, password) == 401, "the data is really gone")
        compose("run", "--rm", "--entrypoint", "restic", "offsite", "restore", "latest", "--target", "/")
        compose("stop", "app")
        compose("run", "--rm", "app", "python", "-m", "app.backup", "restore", made)
        compose("up", "-d", "app", "proxy")
        wait("the app did not come back", lambda: client.get("/healthz").status_code == 200)
        check(sign_in(client, password) == 200, "the account is back, with its password")
        check(len(client.get("/api/packets").json()) == 1, "so is the history")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="packet-try-") as name:
        folder = Path(name)
        folder.chmod(0o755)  # the app in the container is another user
        done = False
        try:
            rehearse(folder)
            done = True
        finally:
            if not done:
                print(compose("logs", "--tail", "40"))
            compose("down", "-v", "--remove-orphans")
    print("The whole setup works, and a lost server can be brought back.")


if __name__ == "__main__":
    main()
