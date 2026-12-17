"""End to end tests. Run by e2e.sh inside the network of the stack.

This script plays the part of the mail clients and of another mail server.
"""

from datetime import timedelta
from email.message import EmailMessage
import imaplib
import os
from pathlib import Path
import queue
import smtplib
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, "/srv/modoboa")
os.environ["DJANGO_SETTINGS_MODULE"] = "instance.settings"

import django  # noqa: E402

django.setup()

from django.utils import timezone  # noqa: E402

import django_rq  # noqa: E402
from oauth2_provider.models import get_access_token_model  # noqa: E402

from modoboa.admin.jobs import handle_mailbox_operations  # noqa: E402
from modoboa.admin.models import Mailbox, MailboxOperation, Quota  # noqa: E402
from modoboa.core.models import LocalConfig, User  # noqa: E402
from modoboa.lib import dovecot  # noqa: E402
from modoboa.transport.models import Transport  # noqa: E402

ALICE = "alice@example.test"
BOB = "bob@example.test"
EXTERNAL = "someone@external.test"
PASSWORD = "Passw0rd-e2e"

socket.setdefaulttimeout(60)

tls = ssl.create_default_context(cafile="/certs/tls.crt")
tls.check_hostname = False  # the certificate is for the public name

outgoing = queue.Queue()


class ExternalServer(socketserver.StreamRequestHandler):
    """Minimal SMTP server, which receives what Postfix sends outside."""

    def reply(self, text):
        self.wfile.write(text.encode() + b"\r\n")

    def handle(self):
        self.reply("220 external.test")
        for line in self.rfile:
            verb = line[:4].upper()
            if verb == b"DATA":
                self.reply("354 go ahead")
                outgoing.put(b"".join(iter(self.rfile.readline, b".\r\n")))
            elif verb == b"QUIT":
                self.reply("221 bye")
                return
            self.reply("250 ok")


def wait_for(description, function, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = function()
        if result:
            return result
        time.sleep(0.5)
    raise AssertionError(f"Timeout: {description}")


def message(sender, recipient, subject):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, recipient, subject
    msg.set_content("Hello")
    return msg


def expect_refused(function, *codes):
    try:
        function()
    except smtplib.SMTPRecipientsRefused as error:
        code = next(iter(error.recipients.values()))[0]
    except smtplib.SMTPResponseException as error:
        code = error.smtp_code
    else:
        raise AssertionError("The message was accepted")
    assert code in codes, f"{code} not in {codes}"


def send_from_outside(recipient, subject, sender=EXTERNAL):
    with smtplib.SMTP("postfix", 25, local_hostname="mx.external.test") as smtp:
        assert not smtp.has_extn("auth"), "AUTH offered on port 25"
        smtp.send_message(message(sender, recipient, subject))


def submit(port, sender, recipient, subject, login=ALICE, password=PASSWORD):
    if port == 465:
        smtp = smtplib.SMTP_SSL("postfix", port, context=tls)
    else:
        smtp = smtplib.SMTP("postfix", port)
        smtp.ehlo()
        assert not smtp.has_extn("auth"), "AUTH offered without TLS"
        smtp.starttls(context=tls)
    with smtp:
        smtp.login(login, password)
        smtp.send_message(message(sender, recipient, subject))


def received(login, subject):
    with imaplib.IMAP4_SSL("dovecot", 993, ssl_context=tls) as imap:
        imap.login(login, PASSWORD)
        imap.select("INBOX", readonly=True)
        return imap.search(None, "SUBJECT", f'"{subject}"')[1][0].split()


def xoauth2(login, token):
    with imaplib.IMAP4_SSL("dovecot", 993, ssl_context=tls) as imap:
        imap.authenticate(
            "XOAUTH2", lambda _: f"user={login}\1auth=Bearer {token}\1\1".encode()
        )
        return imap.select("INBOX", readonly=True)[0]


def create_accounts():
    with tempfile.NamedTemporaryFile("w", suffix=".csv") as csv:
        csv.write("domain;example.test;0;10;True\n")
        for address in (ALICE, BOB):
            csv.write(f"account;{address};{PASSWORD};;;True;SimpleUsers;{address};0\n")
        csv.flush()
        subprocess.run(
            [
                *(sys.executable, "/srv/modoboa/manage.py", "modo", "import"),
                *("--crypt-passwords", csv.name),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    # Deliver the messages for external.test to this script
    Transport.objects.create(
        pattern="external.test", service="smtp", next_hop="[tester]:2525"
    )


def test_incoming():
    send_from_outside(ALICE, "incoming")
    wait_for("incoming message", lambda: received(ALICE, "incoming"))


def test_unknown_recipient():
    expect_refused(lambda: send_from_outside("nobody@example.test", "x"), 550)


def test_relay_denied():
    expect_refused(lambda: send_from_outside("a@other.test", "x"), 554)
    expect_refused(lambda: send_from_outside("a@other.test", "x", sender=ALICE), 554)


def test_submission():
    for port in (465, 587):
        submit(port, ALICE, BOB, f"internal {port}")
        wait_for("internal message", lambda p=port: received(BOB, f"internal {p}"))


def test_submission_refused():
    expect_refused(lambda: submit(587, ALICE, BOB, "x", password="wrong"), 535)
    # Alice can't send as Bob
    expect_refused(lambda: submit(587, BOB, EXTERNAL, "x"), 553)


def test_outgoing():
    submit(587, ALICE, EXTERNAL, "outgoing")
    content = outgoing.get(timeout=60)
    assert b"Subject: outgoing" in content
    # The address of the user must not leak
    assert b"Authenticated sender" not in content, content


def test_oauth2():
    token = get_access_token_model().objects.create(
        user=User.objects.get(username=ALICE),
        token="e2e-token",
        expires=timezone.now() + timedelta(hours=1),
        scope="read write",
    )
    assert xoauth2(ALICE, token.token) == "OK"
    for login, value in ((ALICE, "unknown"), (BOB, token.token)):
        try:
            xoauth2(login, value)
        except imaplib.IMAP4.error:
            continue
        raise AssertionError(f"{value} accepted for {login}")


def test_managesieve():
    with socket.create_connection(("dovecot", 4190), 10) as sock:
        assert b"SIEVE" in sock.recv(4096)


def test_quota():
    def usage():
        quota = Quota.objects.get(username=ALICE)
        return quota.messages and quota.bytes

    wait_for("quota usage in the database", usage)


def test_doveadm_api():
    """The calls Modoboa makes to Dovecot, besides the one for the home."""
    backend = dovecot.get_dovecot_backend()
    with imaplib.IMAP4_SSL("dovecot", 993, ssl_context=tls) as imap:
        imap.login(ALICE, PASSWORD)
        imap.create("Old")
    assert "Old" in backend.list_mailboxes(ALICE)
    backend.delete_mailbox_if_empty(ALICE, "Old")
    assert "Old" not in backend.list_mailboxes(ALICE)

    backend.move_message(ALICE, "Trash", "INBOX", "Subject", "incoming")
    assert not received(ALICE, "incoming")

    backend.put_sieve_script(ALICE, "e2e", "keep;\n")
    assert backend.list_sieve_scripts(ALICE) == ["e2e"]
    assert backend.get_sieve_script(ALICE, "e2e").strip() == "keep;"

    identifier = f"user={BOB}"
    backend.acl_set(ALICE, "INBOX", identifier, ["lookup", "read"])
    assert set(backend.acl_get(ALICE, "INBOX")[identifier]) == {"lookup", "read"}
    backend.acl_delete(ALICE, "INBOX", identifier)
    assert identifier not in backend.acl_get(ALICE, "INBOX")


def test_mailbox_operations():
    home = Path(dovecot.get_dovecot_backend().get_user_home(BOB))
    assert home == Path("/srv/vmail/example.test/bob") and home.is_dir()
    config = LocalConfig.objects.get()
    config._parameters.setdefault("admin", {})["handle_mailboxes"] = True
    config.save()
    MailboxOperation.objects.create(
        mailbox=Mailbox.objects.get(address="bob"), type="delete", argument=str(home)
    )
    django_rq.get_queue("dovecot").enqueue(handle_mailbox_operations)
    wait_for("mailbox removal by the worker", lambda: not home.exists())


server = socketserver.ThreadingTCPServer(("", 2525), ExternalServer)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()

create_accounts()
failures = 0
for name, function in list(globals().items()):
    if name.startswith("test_"):
        try:
            function()
        except Exception as error:
            failures += 1
            print(f"FAIL {name}: {type(error).__name__}: {error}", flush=True)
        else:
            print(f"ok   {name}", flush=True)
sys.exit(1 if failures else 0)
