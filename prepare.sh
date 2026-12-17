#!/bin/sh
# Run as root before the other services, on each start.
set -e

# Modoboa and Dovecot both run with this UID
chown 1000:1000 /volumes/*

cd /volumes/certs
if [ ! -e tls.crt ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
        -subj "/CN=$MODOBOA_HOSTNAME" -addext "subjectAltName=DNS:$MODOBOA_HOSTNAME" \
        -keyout tls.key -out tls.crt
    chown 1000:1000 tls.key tls.crt
fi
