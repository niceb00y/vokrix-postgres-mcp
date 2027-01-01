#!/bin/sh
set -e

: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
export PGDATA="${PGDATA:-/data/pgdata}"
export POSTGRES_DB="${POSTGRES_DB:-vokrix}"
export POSTGRES_USER="${POSTGRES_USER:-postgres}"
export POSTGRES_PORT="${POSTGRES_PORT:-5432}"

mkdir -p /data
chown -R postgres:postgres /data

if [ ! -s "$PGDATA/PG_VERSION" ]; then
  printf '%s' "$POSTGRES_PASSWORD" > /tmp/pgpw
  chown postgres:postgres /tmp/pgpw
  chmod 600 /tmp/pgpw
  su-exec postgres initdb -D "$PGDATA" -U "$POSTGRES_USER" --pwfile=/tmp/pgpw \
    --auth-local=trust --auth-host=scram-sha-256 >/dev/null
  rm -f /tmp/pgpw
fi

# pg_hba.conf is written once by initdb and lives on the volume, so a database
# created by an older image has no entry for the other containers of the account.
# Ensure it on every start (idempotent) - the account's own docker network is the
# boundary, every other account is on a different one.
if ! grep -q "0.0.0.0/0" "$PGDATA/pg_hba.conf"; then
  printf 'host    all             all             0.0.0.0/0               scram-sha-256\n' >> "$PGDATA/pg_hba.conf"
fi
if ! grep -q "::/0" "$PGDATA/pg_hba.conf"; then
  printf 'host    all             all             ::/0                    scram-sha-256\n' >> "$PGDATA/pg_hba.conf"
fi
chown postgres:postgres "$PGDATA/pg_hba.conf"

su-exec postgres postgres -D "$PGDATA" \
  -c listen_addresses=0.0.0.0 \
  -c port="$POSTGRES_PORT" \
  -c unix_socket_directories=/var/run/postgresql &

i=0
until pg_isready -h 127.0.0.1 -p "$POSTGRES_PORT" -q; do
  i=$((i + 1))
  if [ "$i" -gt 60 ]; then echo "postgres did not start" >&2; exit 1; fi
  sleep 1
done

if ! su-exec postgres psql -U "$POSTGRES_USER" -d postgres -tAc \
      "select 1 from pg_database where datname='$POSTGRES_DB'" | grep -q 1; then
  su-exec postgres createdb -U "$POSTGRES_USER" "$POSTGRES_DB" || true
fi

exec python3 /app/http_mcp.py
