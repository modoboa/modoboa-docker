#!/bin/sh
# Copy the data of the stack into a new directory, while it runs.
# Usage: backup.sh DIRECTORY
set -eu

if [ $# -ne 1 ]; then
    echo "Usage: $0 DIRECTORY" >&2
    exit 1
fi
if [ -e "$1" ]; then
    echo "$1 already exists" >&2
    exit 1
fi
# It holds the secrets of .env
umask 077
mkdir -p "$1/volumes"
backup=$(cd "$1" && pwd)
cd "$(dirname "$0")"

project=$(docker compose config | sed -n 's/^name: //p')
cp "${COMPOSE_ENV_FILES:-.env}" "$backup/env"

docker compose exec -T postgres pg_dump -U modoboa -Fc modoboa >"$backup/postgres.dump"
docker compose exec -T redis redis-cli SAVE >/dev/null

# Rebuilt on each start, or dumped above. Sockets are created on start too.
skipped="acme_webroot ca postfix_log postfix_maps postgres public rspamd_socket webmail_attachments"
for volume in $(docker compose config --volumes); do
    case " $skipped " in
    *" $volume "*) continue ;;
    esac
    docker compose run --rm --no-deps -T --entrypoint tar \
        -v "${project}_$volume:/volume:ro" postgres \
        --warning=no-file-ignored -C /volume -czf - . \
        >"$backup/volumes/$volume.tar.gz"
done
echo "Backup written to $backup"
