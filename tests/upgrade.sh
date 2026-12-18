#!/bin/sh
# Start the stack of an older version of this repository and run its tests, then
# upgrade it to the current files and check that the data is still there.
# Usage: tests/upgrade.sh GIT_REF [MODOBOA_IMAGE MODOBOA_VERSION]
# The image, if given, is the one of the upgraded stack.
set -eu

if [ $# -ne 1 ] && [ $# -ne 3 ]; then
    echo "Usage: $0 GIT_REF [MODOBOA_IMAGE MODOBOA_VERSION]" >&2
    exit 1
fi
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
old="$tmp/old"

export COMPOSE_PROJECT_NAME=modoboa-upgrade
export COMPOSE_ENV_FILES="$tmp/env"

compose() {
    COMPOSE_FILE=compose.yaml:tests/compose.test.yaml docker compose --profile test "$@"
}
old_compose() {
    COMPOSE_FILE="$old/compose.yaml:$old/tests/compose.test.yaml" \
        docker compose --profile test "$@"
}

cleanup() {
    status=$?
    if [ $status -ne 0 ]; then
        compose ps -a || true
        compose logs --no-color --tail 60 || true
    fi
    compose down -v --remove-orphans >/dev/null 2>&1 || true
    git worktree remove --force "$old" 2>/dev/null || true
    rm -rf "$tmp"
    exit $status
}
trap cleanup EXIT

git worktree add -q --detach "$old" "$1"
# Made at install time, by the old version
ENV_FILE="$tmp/env" "$old/setup.sh" mail.example.test

old_compose build --quiet
old_compose run --rm --use-aliases tester

# Only written by the versions before the images were named in compose.yaml
sed -i '/^MODOBOA_VERSION=edge$/d' "$tmp/env"
if [ $# -eq 3 ]; then
    printf "MODOBOA_IMAGE=%s\nMODOBOA_VERSION=%s\n" "$2" "$3" >>"$tmp/env"
fi
compose build --quiet
COMPOSE_FILE=compose.yaml:tests/compose.test.yaml docker compose up -d --wait --remove-orphans
compose run --rm --use-aliases -e TESTS=check_data tester
echo "OK"
