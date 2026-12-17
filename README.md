# Modoboa with Docker Compose

A complete [Modoboa](https://modoboa.org) mail server on a single host.

**Work in progress, not ready for production.** The web interface, mail, the spam
filter, DKIM signatures and calendars work. Valid TLS certificates, mail
statistics, learning from the messages moved to Junk, backups and upgrades are
still missing.

## Requirements

- Linux with Docker Engine 27 or later (not rootless, not Docker Desktop: they
  hide the address of the clients)
- Docker Compose 2.24 or later
- Ports 25, 80, 143, 443, 465, 587, 993 and 4190 available
- Outgoing connections to ports 25 and 53 (TCP and UDP) allowed

## Usage

```sh
./setup.sh mail.example.com   # creates .env, with random secrets
docker compose up -d
docker compose logs init      # shows the initial password of the admin account
```

The web interface is available at `https://mail.example.com`. A self-signed
certificate is created on the first start.

Keep a copy of `.env`: the data can't be used without it.

To see what the spam filter does: `docker compose exec rspamd rspamc stat`.

## Tests

`tests/e2e.sh` starts the stack in a separate project, without publishing any
port, and exchanges messages through it. To test a local Modoboa image:

```sh
tests/e2e.sh modoboa test
```
