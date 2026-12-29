#!/bin/sh
# Store the app's daily backups (var/backups) somewhere else, encrypted. Runs in the "offsite" container.
# After each success it touches offsite-ok; when that is two days old, /healthz answers no and the alarm goes off.
folder=/srv/var/backups

store() {
  restic cat config >/dev/null 2>&1 || restic init || return 1
  restic unlock  # only locks left behind by a run that was cut off
  restic backup --retry-lock 5m --host packet-formatter --exclude '*.part' --exclude offsite-ok "$folder" || return 1
  touch "$folder/offsite-ok"
  # Tidying up may fail without harm: the backup is stored already.
  restic forget --retry-lock 5m --host packet-formatter --keep-daily 14 --keep-weekly 8 --keep-monthly 6 --prune
  return 0
}

trap 'exit 0' TERM INT
while true; do
  if ! ls -d "$folder"/20*-*[0-9] >/dev/null 2>&1; then
    pause=10  # the app has not made its first backup yet
  elif store; then
    pause=43200
  else
    echo "Storing the backup failed. Trying again in 15 minutes." >&2
    pause=900
  fi
  sleep "$pause" & wait $!
done
