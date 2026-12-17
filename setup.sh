#!/bin/sh
# Create the .env file, with random secrets. Usage: setup.sh HOSTNAME
set -eu

env_file=${ENV_FILE:-.env}

if [ $# -ne 1 ] || ! expr "$1" : '[A-Za-z0-9-]*\.[A-Za-z0-9.-]*$' >/dev/null; then
    echo "Usage: $0 HOSTNAME (for example mail.example.com)" >&2
    exit 1
fi
if [ -e "$env_file" ]; then
    echo "$env_file already exists: its secrets are needed by the existing data" >&2
    exit 1
fi

secret() {
    openssl rand -hex 32
}

# Random private prefix (RFC 4193): no conflict with another network
ipv6_prefix=$(openssl rand -hex 5 | sed -E 's/(..)(....)(....)/fd\1:\2:\3/')

umask 077
cat >"$env_file" <<EOF
MODOBOA_VERSION=edge
MODOBOA_HOSTNAME=$1
TZ=UTC

# First 48 bits of the private IPv6 addresses of the containers
IPV6_PREFIX=$ipv6_prefix

# Don't change these once the stack has started
POSTGRES_PASSWORD=$(secret)
SECRET_KEY=$(secret)
DOVEADM_API_KEY=$(secret)
DOVECOT_OAUTH2_SECRET=$(secret)
RADICALE_OAUTH2_SECRET=$(secret)
OIDC_RSA_PRIVATE_KEY='$(openssl genrsa 4096 2>/dev/null | awk '{printf "%s\\n", $0}')'
EOF
echo "$env_file created"
