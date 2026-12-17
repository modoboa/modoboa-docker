# Modoboa with Docker Compose

A complete [Modoboa](https://modoboa.org) mail server on a single host.

**Work in progress, not ready for production.** Messages can be sent, received
and read over IMAP. The web interface, the spam filter, DKIM signatures,
calendars and valid TLS certificates are still missing.

## Requirements

- Linux with Docker Engine 27 or later (not rootless, not Docker Desktop: they
  hide the address of the clients)
- Docker Compose 2.24 or later
- Ports 25, 143, 465, 587, 993 and 4190 available

## Usage

```sh
./setup.sh mail.example.com   # creates .env, with random secrets
docker compose up -d
docker compose logs init      # shows the initial password of the admin account
```

Keep a copy of `.env`: the data can't be used without it.

A self-signed certificate is created on the first start.

## Tests

`tests/e2e.sh` starts the stack in a separate project, without publishing any
port, and exchanges messages through it. To test a local Modoboa image:

```sh
tests/e2e.sh modoboa test
```
