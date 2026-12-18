#!/bin/sh
# Restore a backup made by backup.sh, on a host without the data of the stack.
# Usage: restore.sh DIRECTORY
set -eu

if [ $# -ne 1 ] || [ ! -f "$1/postgres.dump" ]; then
    echo "Usage: $0 DIRECTORY (made by backup.sh)" >&2
    exit 1
fi
backup=$(cd "$1" && pwd)
cd "$(dirname "$0")"

# The data can't be used without the secrets of this file
env_file=${COMPOSE_ENV_FILES:-.env}
if [ ! -e "$env_file" ]; then
    (umask 077 && cp "$backup/env" "$env_file")
elif ! cmp -s "$env_file" "$backup/env"; then
    echo "$env_file differs from the one of the backup: move it away first" >&2
    exit 1
fi

project=$(docker compose config | sed -n 's/^name: //p')
if [ -n "$(docker volume ls -q --filter "label=com.docker.compose.project=$project")" ]; then
    echo "The stack already has data: nothing restored" >&2
    exit 1
fi

# Creates the volumes
docker compose create --quiet-pull
for archive in "$backup"/volumes/*.tar.gz; do
    volume=$(basename "$archive" .tar.gz)
    docker compose run --rm --no-deps -T --entrypoint tar \
        -v "${project}_$volume:/volume" postgres -C /volume -xzf - <"$archive"
done

docker compose up -d --wait postgres
docker compose exec -T postgres \
    pg_restore -U modoboa -d modoboa --no-owner --exit-on-error <"$backup/postgres.dump"
docker compose up -d
echo "Restored. Check with: docker compose ps"
