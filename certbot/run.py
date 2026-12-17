"""Renew the TLS certificate, and reload Dovecot when it serves an old one.

nginx watches the certificate itself. The smtpd processes of Postfix read it when
they start, and they are regularly replaced.
"""

import base64
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import time
import urllib.request

HOSTNAME = os.environ["MODOBOA_HOSTNAME"]
CERTIFICATE = Path("/certs/tls.pem")
LIVE = Path("/etc/letsencrypt/live/modoboa")


def renew():
    """Do nothing when the current certificate is still valid for long enough."""
    names = [HOSTNAME, *os.environ["TLS_EXTRA_NAMES"].split()]
    subprocess.run(
        ["certbot", "certonly", "--non-interactive", "--agree-tos"]
        + ["--server", os.environ["ACME_SERVER"], "--cert-name", "modoboa"]
        + ["--webroot", "--webroot-path", "/webroot", "--domains", ",".join(names)]
        + ["--keep-until-expiring", "--renew-with-new-domains"]
        + ["--work-dir", "/tmp/work", "--logs-dir", "/tmp/logs"],
        check=True,
    )
    content = (LIVE / "privkey.pem").read_text() + (LIVE / "fullchain.pem").read_text()
    if content != CERTIFICATE.read_text():
        # Replaced at once: the key always matches the certificate
        new = CERTIFICATE.with_suffix(".new")
        new.touch(0o600)
        new.write_text(content)
        new.replace(CERTIFICATE)


def served_by_dovecot():
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with (
        socket.create_connection(("dovecot", 993), 30) as sock,
        context.wrap_socket(sock, server_hostname=HOSTNAME) as tls,
    ):
        return ssl.DER_cert_to_PEM_cert(tls.getpeercert(binary_form=True))


def reload_dovecot():
    key = base64.b64encode(os.environ["DOVEADM_API_KEY"].encode()).decode()
    request = urllib.request.Request(
        "http://dovecot:8080/doveadm/v1",
        data=json.dumps([["reload", {}, "reload"]]).encode(),
        headers={
            "Authorization": f"X-Dovecot-API {key}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        answer = json.load(response)
    if answer[0][0] != "doveadmResponse":
        raise RuntimeError(f"Dovecot can't be reloaded: {answer}")
    print("Dovecot reloaded", flush=True)


while True:
    delay = 3600
    try:
        if os.environ["ACME_SERVER"]:
            renew()
            delay *= 12
        if served_by_dovecot().strip() not in CERTIFICATE.read_text():
            reload_dovecot()
    except Exception as error:
        delay = 3600
        print(f"{error}\nNext attempt in an hour", flush=True)
    time.sleep(delay)
