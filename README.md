# Modoboa with Docker Compose

A complete [Modoboa](https://modoboa.org) mail server on a single host.

**Work in progress, not ready for production.** The web interface, mail, the spam
filter, DKIM signatures, calendars, TLS certificates, statistics, backups and
upgrades work.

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
./check-host.sh               # changes nothing on the host
./setup.sh mail.example.com   # creates .env, with random secrets
docker compose up -d
docker compose logs init      # shows the initial password of the admin account
```

The web interface is available at `https://mail.example.com`.

Keep a copy of `.env`: the data can't be used without it.

The spam filter learns from users: a message they move to Junk is spam, and a
message they move out of it, except to Trash, is not. It uses what it learned once
it knows 200 messages of each kind. To see what it does:
`docker compose exec rspamd rspamc stat`.

## DNS records

For the server, here `mail.example.com` with the address `203.0.113.10`:

- `A` (and `AAAA` for IPv6) records which lead `mail.example.com` to the server.
- The reverse record (PTR) of each address, which leads back to
  `mail.example.com`. It is set at the provider of the address, not in your
  zone. Many servers refuse mail from an address without it.

For each domain, here `example.org`:

| Name | Type | Value |
|---|---|---|
| `example.org` | `MX` | `10 mail.example.com.` |
| `example.org` | `TXT` | `v=spf1 mx -all` |
| `_dmarc.example.org` | `TXT` | `v=DMARC1; p=quarantine` |
| `<selector>._domainkey.example.org` | `TXT` | shown by Modoboa |
| `autoconfig.example.org` | `CNAME` | `mail.example.com.` |
| `autodiscover.example.org` | `CNAME` | `mail.example.com.` |

Enable DKIM on the domain in Modoboa: it creates the key, then shows the record in
the DNS settings of the domain, and checks the other records. The last two records
are optional: see `TLS_EXTRA_NAMES` below.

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

## Address of the clients

The spam filter and fail2ban need the real address of the clients.
`./check-host.sh` checks that containers see it. If it fails for IPv6, look at
`/etc/docker/daemon.json`: `ip6tables` must not be disabled.

Docker opens the published ports by itself: rules made with `ufw` or in the `INPUT`
chain of the firewall don't apply to them.

### fail2ban

fail2ban runs on the host. The files in `fail2ban/` ban the addresses with too many
refused logins, on the web interface, IMAP, ManageSieve, SMTP and CalDAV. The host
needs systemd.

1. Add `LOG_DRIVER=journald` to `.env`, then run `docker compose up -d`.
2. Run `sudo cp -r fail2ban/* /etc/fail2ban/`, then
   `sudo systemctl restart fail2ban`.
3. Check with `sudo fail2ban-client status modoboa-docker`.

The limits are those of fail2ban: 5 failures in 10 minutes by default. Private
addresses used by Docker are never banned.

### Behind a load balancer

Postfix and Dovecot have other ports which get the address of the client with the
PROXY protocol: 20025, 20465, 20587, 20143, 20993 and 24190. **They believe what
they are told: only the load balancer must be able to reach them.** They are not
published by default.

1. Add the address of the load balancer to `.env`: `PROXY_NETWORKS=10.0.0.1`.
   Dovecot refuses the others. Postfix can't: use a private address of this server,
   or a firewall.
2. Publish them instead of the usual ports in `compose.override.yaml`, here with
   `10.0.0.2` as the private address of this server:

   ```yaml
   services:
     postfix:
       ports: !override
         - "10.0.0.2:25:20025"
         - "10.0.0.2:465:20465"
         - "10.0.0.2:587:20587"
     dovecot:
       ports: !override
         - "10.0.0.2:143:20143"
         - "10.0.0.2:993:20993"
         - "10.0.0.2:4190:24190"
   ```

The web interface has no such port: behind a load balancer, it sees the address of
the load balancer instead of the client's.

## Logs

`docker compose logs SERVICE` shows them. Docker keeps them without limit unless
told otherwise: add this to `/etc/docker/daemon.json`, then restart Docker. It
applies to containers created afterwards: run `docker compose up -d --force-recreate`.

```json
{
  "log-opts": { "max-size": "20m", "max-file": "5" }
}
```

With `LOG_DRIVER=journald`, the size of the journal is limited by journald.

Postfix also writes its log in a volume, for the statistics of Modoboa. It starts
a new file each day, and keeps a week of them.

## Backups

```sh
./backup.sh /srv/backups/modoboa-$(date +%F)
```

The stack keeps running. The directory gets the database, `.env`, mailboxes,
calendars, DKIM keys, certificates, the queue of Postfix and what the spam filter
learned. **It holds all the secrets of the server:** keep it out of reach, and copy
it to another host. Messages which arrive during the backup may be missing from it.

To restore it, on a new host or after `docker compose down -v`:

```sh
git clone https://github.com/modoboa/modoboa-docker.git && cd modoboa-docker
./restore.sh /path/to/the/backup
```

The `.env` of the backup is used. The script stops if the stack already has data.

## Upgrades

Each version of this repository is tested with the versions of the images it
names, for example `2.15.0-1` for the first one which uses Modoboa 2.15.0. To
upgrade, read the release notes first, then:

```sh
./backup.sh /srv/backups/modoboa-before-upgrade
git fetch --tags && git checkout 2.15.0-2
docker compose up -d --build --remove-orphans
```

The database is migrated when the stack starts. To come back to the previous
version, once you have checked that the backup is complete:

```sh
git checkout 2.15.0-1
docker compose down -v                  # removes all the data
./restore.sh /srv/backups/modoboa-before-upgrade
```

Messages received since the backup are lost.

A new major version of PostgreSQL can't use the data of the previous one: the
release notes say so, and the database doesn't start. Upgrade with a backup, then
`docker compose down -v`, `git checkout` and `./restore.sh`.

`MODOBOA_VERSION` and `MODOBOA_IMAGE` in `.env` replace the version chosen by this
repository. Older versions of `setup.sh` wrote `MODOBOA_VERSION=edge`: remove it.

## Tests

`tests/e2e.sh` starts the stack in a separate project, without publishing any
port, and exchanges messages through it. Then it backs it up, and restores it on
new volumes. To test a local Modoboa image:

```sh
tests/e2e.sh modoboa test
```

`tests/upgrade.sh 2.15.0-1` starts the stack of that version and runs its tests,
then upgrades it to the current files and checks that the data is still there.
