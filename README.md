# Modoboa with Docker Compose

A complete [Modoboa](https://modoboa.org) mail server on a single host.

**Work in progress, not ready for production.** The web interface, mail, the spam
filter, DKIM signatures, calendars and TLS certificates work. Mail statistics,
learning from the messages moved to Junk, backups and upgrades are still missing.

## Requirements

- Linux with Docker Engine 27 or later (not rootless, not Docker Desktop: they
  hide the address of the clients)
- Docker Compose 2.24 or later
- Ports 25, 80, 143, 443, 465, 587, 993 and 4190 available
- Outgoing connections to ports 25, 53 (TCP and UDP) and 443 allowed
- A DNS record which leads the name of the server to this host. Port 80 must be
  reachable from the Internet to get a certificate

## Usage

```sh
./setup.sh mail.example.com   # creates .env, with random secrets
docker compose up -d
docker compose logs init      # shows the initial password of the admin account
```

The web interface is available at `https://mail.example.com`.

Keep a copy of `.env`: the data can't be used without it.

To see what the spam filter does: `docker compose exec rspamd rspamc stat`.

## TLS certificate

The stack starts with a self-signed certificate, then asks
[Let's Encrypt](https://letsencrypt.org) for a valid one and renews it. By
starting the stack, you accept their
[subscriber agreement](https://letsencrypt.org/repository/). If the certificate
doesn't come, `docker compose logs certbot` tells why. There is a new attempt every
hour, or when you run `docker compose restart certbot`.

Some mail clients look for their settings at `autoconfig.<domain>` or
`autodiscover.<domain>`. Add these names to `TLS_EXTRA_NAMES` in `.env`, then run
`docker compose up -d`. All of them must lead to this server, otherwise the whole
certificate is refused.

To use your own certificate, set `ACME_SERVER=` in `.env`, run
`docker compose up -d`, then install it. Do the same each time it is renewed:

```sh
cat privkey.pem fullchain.pem | docker compose exec -T certbot sh -c \
  'umask 077; cat >/certs/tls.new && mv /certs/tls.new /certs/tls.pem'
docker compose restart certbot
```

Services use a new certificate without being restarted. Connected mail clients
have to reconnect.

## Tests

`tests/e2e.sh` starts the stack in a separate project, without publishing any
port, and exchanges messages through it. To test a local Modoboa image:

```sh
tests/e2e.sh modoboa test
```
