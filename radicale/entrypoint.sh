#!/bin/sh
set -e

# Radicale can't read its settings from the environment
umask 077
sed "s/@OAUTH2_SECRET@/$RADICALE_OAUTH2_SECRET/" /config >/tmp/config

exec python -m radicale -C /tmp/config
