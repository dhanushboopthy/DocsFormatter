# Putting the app on a server

The files are in `deploy/`. They start three programs: the app, a proxy that takes care of HTTPS, and one that stores
the daily backup somewhere else. Try it on your own computer first, it needs only Docker:

```bash
python scripts/try_setup.py    # a few minutes; deletes everything it made
```

## What you need
- **A server** with Ubuntu, 4 GB of memory and 40 GB of disk. LibreOffice needs the memory.
- **A web address,** such as `packets.example.com`, with a DNS record (type A) that points to the server.
- **Storage with another company** for the backups, that speaks S3, such as Backblaze B2 or Cloudflare R2. Create a
  private bucket and a key that may only use this bucket.
- **A monitoring service** that asks a web address every few minutes and sends an email when the answer is not 200.

## First start
On the server, with [Docker installed](https://docs.docker.com/engine/install/ubuntu/):

```bash
git clone https://github.com/dhanushboopthy/DocsFormatter.git && cd DocsFormatter/deploy
cp env.example .env && chmod 600 .env && nano .env     # fill in the address, the AI key and the storage
```

If the repository is private, the server needs a key of its own that can only read it: GitHub, the repository,
Settings, Deploy keys. Then clone `git@github.com:dhanushboopthy/DocsFormatter.git`.

Copy the client's template from your computer. It is not in git:

```bash
scp skin/template.docx USER@SERVER:DocsFormatter/skin/
```

Start it, and add the first admin:

```bash
docker compose --profile offsite up -d --build
docker compose exec app python -m app.accounts add you@example.com "Your Name" --admin
curl https://packets.example.com/healthz               # "ok":true
```

Then:
1. Let the firewall pass only ports 22, 80 and 443.
2. Let Ubuntu install security updates by itself (`unattended-upgrades`), and allow sign-in to the server by key only.
3. Give the monitoring service the address `https://packets.example.com/healthz`. Test the alarm once:
   `docker compose stop app`, wait for the email, `docker compose start app`.
4. Keep `RESTIC_PASSWORD` somewhere that is not this server, such as a password manager. **Without it the stored
   backups cannot be read by anyone.**

Without storage for backups, leave out `--profile offsite` and set `OFFSITE_BACKUP=0`. The daily backup is then only on
the server itself, and is lost with it.

## Beside other apps
When the server already has a web server on ports 80 and 443, ours cannot start there. The app then runs without it,
reachable only from the server itself, and with a limit on the processors it may use.

1. In `deploy/.env`, take the `#` away from `COMPOSE_FILE`, `APP_PORT` and `APP_CPUS`. All commands on this page then
   work as they are. The port must be free: `ss -ltn | grep 8099` shows nothing.
2. Start the app as above.
3. **To try it without a web address,** open a tunnel from your own computer and visit `http://localhost:8099`:
   `ssh -N -L 8099:127.0.0.1:8099 SERVER`. Nobody else can reach it.
4. **To give it a web address,** copy `deploy/nginx.conf.example` to a file of its own, such as
   `/etc/nginx/sites-available/packets`, set the address in it, and link it in `sites-enabled`. Then
   `nginx -t && systemctl reload nginx`, and `certbot --nginx -d packets.example.com` for HTTPS. Do not reload when
   `nginx -t` finds a mistake: it would concern every site on the server.

On such a server, never run `docker system prune` or `docker image prune`: they also remove what belongs to others.

## When the alarm goes off
Open `/healthz`. It names what is wrong:

| Check | What it means |
|---|---|
| No answer at all | The server or the app is down: `docker compose ps`, `docker compose logs --tail 50 app` |
| `skin` | `skin/template.docx` is missing |
| `page_maker` | LibreOffice is missing, so the image is not complete: build it again |
| `disk` | Less than 1 GB is free: `docker system df` shows what uses it. On a server with only this app, `docker image prune` frees some |
| `backup` | No daily backup for two days: see the log of `app` |
| `offsite_backup` | Backups were not stored for two days: see the log of `offsite` |

The logs have no text, file names or emails in them, so they can be sent to whoever helps. Errors say what kind they
are and where they happened; their message is left out, as it can quote a packet. Packets are named by their id, which
is also in the address of the page. The logs do have the internet addresses of visitors.

## A new version
```bash
cd DocsFormatter && git pull && cd deploy
docker compose exec app python -m app.backup           # to be safe
docker compose --profile offsite up -d --build
```
Work that was going on is put back as it was, and can be started again. Do this every month even without changes in
the app: `docker compose build --pull` brings the security updates of LibreOffice and Python.

## Backups
A backup has the accounts, the history, the saved layouts and the suggestions. It has no packets: those are deleted
24 hours after last use, and people have the originals. The server keeps 7 days; the storage keeps 14 days, 8 weeks and
6 months.

**Put back one that is still on the server:**
```bash
docker compose exec app ls /srv/var/backups
docker compose stop app
docker compose run --rm app python -m app.backup restore /srv/var/backups/2027-01-15
docker compose up -d app
```
What was there before is moved aside to `/srv/var/before-restore-...`, not deleted. Everyone has to sign in again.

**On a new server, after losing the old one:** do the first start as above, without adding an admin and without
`--profile offsite`. Then:
```bash
docker compose --profile offsite run --rm --entrypoint restic offsite restore latest --target /
docker compose exec app ls /srv/var/backups            # take the newest from before the loss
docker compose stop app
docker compose run --rm app python -m app.backup restore /srv/var/backups/2027-01-15
docker compose --profile offsite up -d
```

`scripts/try_setup.py` does exactly this, and GitHub runs it on every pull request. Still, try it once with the real
storage before the client starts, and then every few months.
