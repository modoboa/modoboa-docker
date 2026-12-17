#!/bin/sh
# Run by the nginx image on start: reload nginx when the certificate changes

current=$(md5sum /certs/tls.pem)
while sleep 10; do
    new=$(md5sum /certs/tls.pem)
    if [ "$new" != "$current" ]; then
        nginx -s reload && current=$new
    fi
done &
