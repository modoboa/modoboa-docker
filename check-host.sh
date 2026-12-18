#!/bin/sh
# Check that this host can run the stack, without changing anything on it.
set -u

image=nginx:1.30-alpine
ports="25 80 143 443 465 587 993 4190"
name=modoboa-check-$$
failures=0

ok() {
    echo "ok   $1"
}
warn() {
    echo "WARN $1" >&2
}
fail() {
    echo "FAIL $1" >&2
    failures=$((failures + 1))
}
cleanup() {
    docker rm -f "$name" >/dev/null 2>&1
    docker network rm "$name" >/dev/null 2>&1
}
trap cleanup EXIT
trap 'exit 1' INT TERM

# at_least VERSION MAJOR MINOR
at_least() {
    echo "$1" | awk -F '[.v]' -v major="$2" -v minor="$3" \
        '{ if ($1 == "") { $1 = $2; $2 = $3 } exit !($1 > major || ($1 == major && $2 >= minor)) }'
}

cd "$(dirname "$0")" || exit 1
if ! info=$(docker info --format '{{.OperatingSystem}} {{.SecurityOptions}}' 2>&1); then
    fail "Docker can't be used: $info"
    exit 1
fi
case "$info" in
*"Docker Desktop"* | *rootless*)
    fail "Docker Desktop and rootless Docker hide the address of the clients"
    ;;
esac

version=$(docker version --format '{{.Server.Version}}')
if at_least "$version" 27 0; then ok "Docker $version"; else fail "Docker $version is too old: 27 or later is needed"; fi
version=$(docker compose version --short 2>/dev/null)
if at_least "$version" 2 24; then ok "Docker Compose $version"; else fail "Docker Compose 2.24 or later is needed"; fi

# Commands which need the network of the host run in a container: nothing to install
on_host() {
    docker run --rm --network host "$image" "$@"
}

# Unless this stack is the one which uses them
if [ -z "$(docker ps -q --filter "label=com.docker.compose.project.working_dir=$PWD")" ]; then
    listening=$(on_host netstat -ltn | awk '{ sub(/.*:/, "", $4); print $4 }')
    for port in $ports; do
        if echo "$listening" | grep -qx "$port"; then
            fail "port $port is already used"
        fi
    done
fi

# A server which answers with the address of its client
# shellcheck disable=SC2016
server='echo "server { listen 80; listen [::]:80; return 200 \$remote_addr; }" >/etc/nginx/conf.d/default.conf
exec nginx -g "daemon off;"'
if ! error=$(docker network create --ipv6 "$name" 2>&1 >/dev/null); then
    fail "Docker can't create a network with IPv6: $error"
    exit 1
fi
if ! error=$(docker run -d --name "$name" --network "$name" -p 80 "$image" sh -c "$server" 2>&1 >/dev/null); then
    fail "a container can't publish a port: $error"
    exit 1
fi
port=$(docker port "$name" 80 | sed -n '1s/.*://p')
port6=$(docker port "$name" 80 | sed -n 's/^\[::\]://p')

logs=$(docker inspect -f '{{.HostConfig.LogConfig.Type}} {{index .HostConfig.LogConfig.Config "max-size"}}' "$name")
case "$logs" in
"json-file "?*) ok "logs of the containers are limited" ;;
*) warn "Docker keeps the logs of the containers without limit: see Logs in README.md" ;;
esac

# check_address FAMILY PORT DESTINATION: the destination is only used to find the
# address of the host, nothing is sent to it
check_address() {
    address=$(on_host ip "-$1" route get "$3" 2>/dev/null | sed -n 's/.* src \([^ ]*\).*/\1/p')
    if [ -z "$address" ]; then
        echo "     no IPv$1 address on this host"
        return
    fi
    url="http://$address:$2/"
    [ "$1" = 6 ] && url="http://[$address]:$2/"
    seen=$(on_host curl -gsS --retry 10 --retry-connrefused --retry-delay 1 -m 5 "$url" 2>&1)
    if [ "$seen" = "$address" ]; then
        ok "containers see the IPv$1 address of the clients"
    else
        fail "containers don't see the IPv$1 address of the clients: $seen instead of $address"
    fi
}
check_address 4 "$port" 192.0.2.1
check_address 6 "$port6" 2001:db8::1

[ "$failures" -eq 0 ]
