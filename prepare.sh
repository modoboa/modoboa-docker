#!/bin/sh
# Run as root before the other services, on each start.
set -e

# Modoboa, Dovecot, Radicale and rspamd run with this UID
chown 1000:1000 /volumes/*

cd /volumes/certs
if [ ! -e tls.crt ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
        -subj "/CN=$MODOBOA_HOSTNAME" -addext "subjectAltName=DNS:$MODOBOA_HOSTNAME" \
        -keyout tls.key -out tls.crt
    chown 1000:1000 tls.key tls.crt
fi

# Between Modoboa and Dovecot
if [ ! -e dovecot.crt ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
        -subj "/CN=dovecot" -addext "subjectAltName=DNS:dovecot" \
        -keyout dovecot.key -out dovecot.crt
    chown 1000:1000 dovecot.key dovecot.crt
fi

# What Modoboa trusts. It uses the public name of the server for Radicale.
cat /etc/ssl/certs/ca-certificates.crt tls.crt dovecot.crt >/volumes/ca/ca-bundle.crt
