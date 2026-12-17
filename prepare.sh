#!/bin/sh
# Run as root before the other services, on each start.
set -e

# Modoboa, Dovecot, Radicale and rspamd run with this UID
chown 1000:1000 /volumes/*

cd /volumes/certs
# Until certbot gets a valid one
if [ ! -e tls.pem ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
        -subj "/CN=$MODOBOA_HOSTNAME" -addext "subjectAltName=DNS:$MODOBOA_HOSTNAME" \
        -keyout /tmp/tls.key -out /tmp/tls.crt
    cat /tmp/tls.key /tmp/tls.crt | install -o 1000 -g 1000 -m 600 /dev/stdin tls.pem
    rm /tmp/tls.key
fi

# Between Modoboa and Dovecot
if [ ! -e dovecot.crt ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
        -subj "/CN=dovecot" -addext "subjectAltName=DNS:dovecot" \
        -keyout dovecot.key -out dovecot.crt
    chown 1000:1000 dovecot.key dovecot.crt
fi

# What Modoboa trusts. It uses the public name of the server for Radicale.
# The private key is in the same file: keep only the certificates.
sed -n '/BEGIN CERTIFICATE/,/END CERTIFICATE/p' \
    /etc/ssl/certs/ca-certificates.crt tls.pem dovecot.crt >/volumes/ca/ca-bundle.crt
