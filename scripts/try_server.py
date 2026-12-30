"""Send one packet through a running server and check the result: python scripts/try_server.py URL PACKET.docx

For a server without accounts (SIGN_IN=0) and a packet with a saved layout. The automatic tests use it to see
that the finished image really converts, with the LibreOffice inside it. See also try_setup.py.
"""

import sys
import time
from pathlib import Path

import httpx

WAIT_S = 180


def convert(client: httpx.Client, packet: Path) -> str:
    """Upload, wait, download. Returns a line about the result; ends the program if something is wrong."""
    answer = client.post("/api/jobs", data={"level": "D", "subject": "ELA", "week": "1"},
                         files={"file": (packet.name, packet.read_bytes())})
    if answer.status_code != 200:
        sys.exit(f"The upload was refused: {answer.text}")
    job, end = answer.json(), time.monotonic() + WAIT_S
    while job["working"]:
        if time.monotonic() > end:
            sys.exit(f"Not finished after {WAIT_S} seconds.")
        time.sleep(1)
        job = client.get(f"/api/jobs/{job['id']}").json()
    if job["state"] != "OUTPUT_VALIDATED" or not all(job["downloads"].values()):
        sys.exit(f"The packet was not converted: {job['state']} {job['messages']}")
    for kind, start in (("docx", b"PK"), ("pdf", b"%PDF")):
        if not client.get(job["downloads"][kind]).content.startswith(start):
            sys.exit(f"The {kind} file is not right.")
    for side, pages in job["pages"].items():
        if not pages or not client.get(f"/api/jobs/{job['id']}/pages/{side}/{pages}.jpg").content.startswith(b"\xff\xd8"):
            sys.exit(f"The pages {side} cannot be shown.")
    report = job["report"]
    return f"Converted: {report['old_pages']} pages before, {report['new_pages']} after."


def main(url: str, packet: Path) -> str:
    base, _, key = url.partition("?")  # the program for one computer has a key in its address.txt
    with httpx.Client(base_url=base, timeout=30, verify=base.startswith("https:")) as client:  # plain http has no certificate
        health = client.get("/healthz")
        if health.status_code != 200:
            sys.exit(f"The server is not ready: {health.text}")
        if key:
            client.get(f"/?{key}")  # for its cookie
        return convert(client, packet)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    print(main(sys.argv[1], Path(sys.argv[2])))
