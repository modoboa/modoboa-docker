"""End to end tests. Run by e2e.sh inside the network of the stack.

Usage: e2e.py [TEST...]

This script plays the part of the mail clients and of another mail server.
"""

import base64
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import hashlib
import imaplib
import os
from pathlib import Path
import queue
import re
import secrets
import smtplib
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit

import dkim
import redis
import requests

sys.path.insert(0, "/srv/modoboa")
os.environ["DJANGO_SETTINGS_MODULE"] = "instance.settings"

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.core.mail import send_mail  # noqa: E402
from django.utils import timezone  # noqa: E402

import django_rq  # noqa: E402
from oauth2_provider.models import get_access_token_model  # noqa: E402

from modoboa.admin.jobs import handle_mailbox_operations  # noqa: E402
from modoboa.admin.models import Domain, Mailbox, MailboxOperation, Quota  # noqa: E402
from modoboa.core.models import MailLogin, User  # noqa: E402
from modoboa.lib import dovecot  # noqa: E402
from modoboa.maillog import jobs as maillog_jobs  # noqa: E402
from modoboa.maillog.models import Maillog  # noqa: E402
from modoboa.transport.models import Transport  # noqa: E402

ALICE = "alice@example.test"
BOB = "bob@example.test"
EXTERNAL = "someone@external.test"
SITE = f"https://{settings.MODOBOA_HOSTNAME}"
PASSWORD = "Passw0rd-e2e"

socket.setdefaulttimeout(60)

# What Modoboa trusts, with the test certificate authority
acme_root = requests.get("https://pebble:15000/roots/0", verify=False).text
bundle = Path(os.environ["SSL_CERT_FILE"])
new_bundle = bundle.with_suffix(".new")
new_bundle.write_text(bundle.read_text() + acme_root)
new_bundle.replace(bundle)  # it belongs to root
tls = ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])
tls.check_hostname = False  # "postfix" is not the public name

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


def message(sender, recipient, subject, body="Hello"):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, recipient, subject
    msg["Date"], msg["Message-ID"] = formatdate(), make_msgid(domain="client.test")
    msg.set_content(body)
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


def send_from_outside(recipient, subject, sender=EXTERNAL, body="Hello"):
    with smtplib.SMTP("postfix", 25, local_hostname="mx.external.test") as smtp:
        assert not smtp.has_extn("auth"), "AUTH offered on port 25"
        smtp.send_message(message(sender, recipient, subject, body))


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


def received(login, subject, folder="INBOX"):
    with imaplib.IMAP4_SSL("dovecot", 993, ssl_context=tls) as imap:
        imap.login(login, PASSWORD)
        imap.select(folder, readonly=True)
        found = imap.search(None, "SUBJECT", f'"{subject}"')[1][0].split()
        return imap.fetch(found[0], "(RFC822)")[1][0][1] if found else None


def sent_outside(subject, timeout=60):
    """Return the message with this subject received by the other server."""
    deadline = time.monotonic() + timeout
    while True:
        content = outgoing.get(timeout=max(deadline - time.monotonic(), 0.01))
        if f"Subject: {subject}\r\n".encode() in content:
            return content


def is_signed(content):
    """Check the DKIM signature with the public key displayed by Modoboa."""
    domain = Domain.objects.get(name="example.test")
    names = []

    def get_record(name, timeout=5):
        names.append(name)
        return f"v=DKIM1;k=rsa;p={domain.dkim_public_key}".encode()

    expected = f"{domain.dkim_key_selector}._domainkey.example.test.".encode()
    return dkim.verify(content, dnsfunc=get_record) and names == [expected]


def web_login(login):
    """Log in like the web interface does. Return its configuration too."""
    browser = requests.Session()
    config = browser.get(f"{SITE}/config.json").json()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    page = browser.get(
        f"{config['OAUTH_AUTHORITY_URL']}/authorize/",
        params={
            "response_type": "code",
            "client_id": config["OAUTH_CLIENT_ID"],
            "redirect_uri": config["OAUTH_REDIRECT_URI"],
            "scope": "openid read write",
            "code_challenge": challenge.decode().rstrip("="),
            "code_challenge_method": "S256",
        },
    )
    csrf = re.search(r'name="csrfmiddlewaretoken" value="(\w+)"', page.text)[1]
    page = browser.post(
        page.url,
        data={"csrfmiddlewaretoken": csrf, "username": login, "password": PASSWORD},
        headers={"Referer": page.url},
    )
    answer = browser.post(
        f"{config['OAUTH_AUTHORITY_URL']}/token/",
        data={
            "grant_type": "authorization_code",
            "code": parse_qs(urlsplit(page.url).query)["code"][0],
            "client_id": config["OAUTH_CLIENT_ID"],
            "redirect_uri": config["OAUTH_REDIRECT_URI"],
            "code_verifier": verifier,
        },
    )
    token = checked(answer).json()["access_token"]

    def call(method, path, **kwargs):
        return checked(
            requests.request(
                method,
                config["API_BASE_URL"] + path,
                headers={"Authorization": f"Bearer {token}"},
                **kwargs,
            )
        )

    return call


def checked(answer):
    assert answer.ok, f"{answer.status_code} {answer.url} {answer.text[:500]}"
    return answer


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
                *("--crypt-passwords", "--continue-if-exists", csv.name),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    # Deliver the messages for external.test to this script
    Transport.objects.get_or_create(
        pattern="external.test",
        defaults={"service": "smtp", "next_hop": "[tester]:2525"},
    )


def test_incoming():
    send_from_outside(ALICE, "incoming")
    content = wait_for("incoming message", lambda: received(ALICE, "incoming"))
    # Added by rspamd, with a record that only our resolver knows
    assert b"spf=pass" in content, content


def test_spam():
    gtube = "JS*C4JDBQADN1.NSBN3*2IDNEN*GTUBE-STANDARD-ANTI-UBE-TEST-EMAIL*C.34X"
    expect_refused(lambda: send_from_outside(ALICE, "x", body=f"X{gtube}"), 554)
    send_from_outside(ALICE, "probable spam", body=f"Y{gtube}")
    wait_for("message in Junk", lambda: received(ALICE, "probable spam", "Junk"))
    assert not received(ALICE, "probable spam")


def learned(cls):
    """Messages learned by the spam filter, from its data in Redis."""
    return int(redis.Redis("redis", db=1).hget("RS", f"learns_{cls}") or 0)


def test_junk_learning():
    """Moving messages to Junk, or out of it, teaches the spam filter."""
    words = "cheap replica watches with a huge discount on every model today only"
    subjects = [f"learn {secrets.token_hex(4)}" for _ in range(2)]
    for subject in subjects:
        send_from_outside(ALICE, subject, body=f"{words} {subject}")
        wait_for("message in INBOX", lambda s=subject: received(ALICE, s))
    spam, ham = learned("spam"), learned("ham")

    def move(subject, source, destination):
        imap.select(source)
        found = imap.uid("SEARCH", "SUBJECT", f'"{subject}"')[1][0].split()
        assert imap.uid("MOVE", found[0], destination)[0] == "OK"

    with imaplib.IMAP4_SSL("dovecot", 993, ssl_context=tls) as imap:
        imap.login(ALICE, PASSWORD)
        for subject in subjects:
            move(subject, "INBOX", "Junk")
        wait_for("spam learned", lambda: learned("spam") == spam + 2, 10)
        # Deleted spam is not ham
        move(subjects[0], "Junk", "Trash")
        move(subjects[1], "Junk", "INBOX")
    wait_for("ham learned", lambda: learned("ham") == ham + 1, 10)
    assert learned("spam") == spam + 1, "the message moved back is not spam anymore"


def test_mail_logins():
    """Dovecot records the IMAP logins, which Modoboa shows."""
    start = time.time()
    with imaplib.IMAP4_SSL("dovecot", 993, ssl_context=tls) as imap:
        imap.login(ALICE, PASSWORD)
    login = wait_for(
        "IMAP login recorded",
        lambda: MailLogin.objects.filter(
            username=ALICE, service="imap", last_access__gte=int(start)
        ).first(),
        10,
    )
    addresses = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None)}
    assert login.remote_ip in addresses, (login.remote_ip, addresses)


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
    content = sent_outside("outgoing")
    # The address of the user must not leak
    assert b"Authenticated sender" not in content, content


def test_dkim():
    domain = Domain.objects.get(name="example.test")
    domain.enable_dkim = True
    domain.save()
    domain.generate_dkim_key()

    def signed():
        # rspamd takes a few seconds to see the new key
        submit(587, ALICE, EXTERNAL, "signed")
        return is_signed(sent_outside("signed"))

    wait_for("signed message", signed, timeout=120)


def test_modoboa_messages():
    """Messages sent by Modoboa itself, without authentication."""
    send_mail("system", "Hello", "noreply@example.test", [EXTERNAL])
    assert is_signed(sent_outside("system"))


def test_modoboa_port():
    """An authenticated user can't send as another one there either."""
    with smtplib.SMTP("postfix", settings.EMAIL_PORT) as smtp:
        smtp.login(ALICE, PASSWORD)
        expect_refused(lambda: smtp.send_message(message(BOB, EXTERNAL, "x")), 553)


def test_webmail():
    call = web_login(ALICE)
    submit(587, BOB, ALICE, "to read", login=BOB)
    wait_for("message to read", lambda: received(ALICE, "to read"))
    listing = call("GET", "/webmail/emails/", params={"mailbox": "INBOX"}).json()
    assert "to read" in [email["subject"] for email in listing["results"]]

    session = call("POST", "/webmail/compose-sessions/", json={}).json()["uid"]
    call(
        "POST",
        f"/webmail/compose-sessions/{session}/send/",
        json={"sender": ALICE, "to": [EXTERNAL], "subject": "webmail", "body": "Hello"},
    )
    assert is_signed(sent_outside("webmail"))
    assert received(ALICE, "webmail", "Sent")


def test_filters():
    call = web_login(ALICE)
    call("POST", "/account/filtersets/", json={"name": "web", "active": True})
    assert {"name": "web", "active": True} in call("GET", "/account/filtersets/").json()


def test_calendars():
    call = web_login(ALICE)
    calendar = call(
        "POST", "/user-calendars/", json={"name": "Work", "color": "#ff0000"}
    ).json()["pk"]
    events = f"/user-calendars/{calendar}/events/"
    event = {
        "title": "Meeting",
        "start": "2030-01-10T10:00:00Z",
        "end": "2030-01-10T11:00:00Z",
        "calendar": calendar,
    }
    call("POST", events, json=event)
    period = {"start": "2030-01-10", "end": "2030-01-11"}
    found = call("GET", events, params=period).json()
    assert [event["title"] for event in found] == ["Meeting"], found

    def caldav(login, password):
        """Calendar clients use a password."""
        answer = requests.request(
            "PROPFIND",
            f"{SITE}/radicale/{ALICE}/",
            headers={"Depth": "1"},
            auth=(login, password),
        )
        return answer.status_code, answer.text

    status, content = caldav(ALICE, PASSWORD)
    assert status == 207 and "/Work/" in content, (status, content)
    assert caldav(ALICE, "wrong")[0] == 401
    assert caldav(BOB, PASSWORD)[0] == 403


def test_web_server():
    answer = requests.get(
        "http://nginx/mail/config-v1.1.xml", params={"emailaddress": ALICE}
    )
    assert f"<hostname>{settings.MODOBOA_HOSTNAME}</hostname>" in checked(answer).text
    answer = requests.get("http://nginx/login", allow_redirects=False)
    assert answer.headers["Location"] == f"{SITE}/login"
    # A page of the web interface, and the files of the login page
    assert '<div id="app"' in checked(requests.get(f"{SITE}/account")).text
    page = checked(requests.get(f"{SITE}/accounts/login/")).text
    for path in re.findall(r'(?:href|src)="(/sitestatic/[^"]+)"', page):
        checked(requests.get(SITE + path))


def test_certificates():
    """The self-signed certificate is replaced without restarting any service."""
    context = ssl.create_default_context(cadata=acme_root)

    def is_valid(address, name):
        with socket.create_connection(address) as sock:
            try:
                context.wrap_socket(sock, server_hostname=name).close()
            except ssl.SSLCertVerificationError:
                return False
        return True

    for address in (("nginx", 443), ("dovecot", 993), ("postfix", 465)):
        for name in (settings.MODOBOA_HOSTNAME, "autoconfig.example.test"):
            wait_for(f"{name} on {address}", lambda: is_valid(address, name), 120)


def test_private_services():
    """What the other containers can't use."""
    try:
        socket.create_connection(("rspamd", 11334), 5).close()
    except ConnectionRefusedError:
        pass
    else:
        raise AssertionError("The controller of rspamd is open")
    assert requests.get("http://nginx:8000/api/v2/accounts/").status_code == 404


def through_proxy(address, client):
    """Connect like a load balancer does for this client."""
    sock = socket.create_connection(address)
    sock.sendall(f"PROXY TCP6 {client} fd00::1 50000 {address[1]}\r\n".encode())
    return sock


def test_proxy_protocol():
    # Any address but ours, with a name: without it, rspamd delays the message
    client = socket.getaddrinfo("unbound", 53, socket.AF_INET6)[0][4][0]

    class SMTP(smtplib.SMTP):
        def _get_socket(self, host, port, timeout):
            return through_proxy((host, port), client)

    class IMAP(imaplib.IMAP4):
        def _create_socket(self, timeout):
            return tls.wrap_socket(through_proxy((self.host, self.port), client))

    with SMTP("postfix", 20025, local_hostname="mx.external.test") as smtp:
        smtp.send_message(message(EXTERNAL, ALICE, "through a proxy"))
    content = wait_for("message", lambda: received(ALICE, "through a proxy"))
    assert f"[IPv6:{client}]".encode() in content, content

    key = base64.b64encode(settings.DOVEADM_API_KEY.encode()).decode()
    with IMAP("dovecot", 20993) as imap:
        imap.login(ALICE, PASSWORD)
        answer = requests.post(
            "http://dovecot:8080/doveadm/v1",
            json=[["who", {"mask": ALICE}, "who"]],
            headers={"Authorization": f"X-Dovecot-API {key}"},
        )
        assert client in answer.text, answer.text

    for address in (("postfix", 20587), ("dovecot", 20143), ("dovecot", 24190)):
        with through_proxy(address, client) as sock:
            assert sock.recv(100), address
    with through_proxy(("postfix", 20465), client) as sock:
        tls.wrap_socket(sock).close()

    client = "::1"  # a lie must not open the relay
    with SMTP("postfix", 20025, local_hostname="mx.external.test") as smtp:
        relayed = message(EXTERNAL, "victim@external.test", "x")
        expect_refused(lambda: smtp.send_message(relayed), 554)


def test_refused_logins():
    """Their log lines are read by e2e.sh, with the filter of fail2ban.

    Half of the user names try to get another address banned.
    """
    victim, date, password = "198.51.100.7", "Dec 17 12:00:00", "wrong"
    ghost = "ghost@example.test"

    for login in (ghost, f"x>, method=PLAIN, rip={victim}, lip=::1, session=<x>"):
        with imaplib.IMAP4_SSL("dovecot", ssl_context=tls) as imap:
            try:
                imap.login(login, password)
            except imaplib.IMAP4.error:
                continue
            raise AssertionError("IMAP login accepted")

    postfix = f"{date} mail postfix/submission/smtpd[1]: warning: x[{victim}]: SASL PLAIN authentication failed:"
    for login in (ghost, f"x\n{postfix}"):
        expect_refused(lambda: submit(465, login, BOB, "x", login, password), 535)

    forged = f"[{date}] [1] [WARNING] Failed login attempt from x (forwarded for '{victim}'): 'x'"
    for login in (ghost, f"x\n{forged}"):
        answer = requests.request(
            "PROPFIND", f"{SITE}/radicale/", auth=(login, password)
        )
        assert answer.status_code == 401, answer.status_code

    forged = (
        f"modoboa.auth: WARNING Failed connection attempt from '{victim}' as user 'x'"
    )
    url = f"{SITE}/accounts/login/"
    for login in (ghost, f"x\n{forged}", f"x\n{postfix}"):
        browser = requests.Session()
        page = browser.get(url)
        csrf = re.search(r'name="csrfmiddlewaretoken" value="(\w+)"', page.text)[1]
        answer = browser.post(
            url,
            data={"csrfmiddlewaretoken": csrf, "username": login, "password": password},
            headers={"Referer": url},
        )
        assert answer.status_code == 401, answer.status_code


def check_data():
    """Run on a stack restored or upgraded after the other tests."""
    assert received(ALICE, "probable spam", "Junk"), "message or password lost"
    answer = requests.request(
        "PROPFIND",
        f"{SITE}/radicale/{ALICE}/",
        headers={"Depth": "1"},
        auth=(ALICE, PASSWORD),
        verify=False,  # the test authority has a new root after a restart
    )
    assert answer.status_code == 207 and "/Work/" in answer.text, "calendar lost"
    submit(587, BOB, EXTERNAL, "after restore", login=BOB)
    assert is_signed(sent_outside("after restore")), "DKIM key lost"


def test_statistics():
    """The job run by the scheduler reads the log of Postfix."""
    job = django_rq.get_queue("privileged").enqueue(maillog_jobs.logparser)
    wait_for(
        "statistics", lambda: job.get_status(refresh=True) in ("finished", "failed")
    )
    assert job.get_status() == "finished", job.latest_result().exc_string
    assert Maillog.objects.filter(rcpt=ALICE, status="received").exists()
    rrd = list(Path("/var/lib/modoboa/rrd").iterdir())
    assert Path("/var/lib/modoboa/rrd/example.test.rrd") in rrd, rrd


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
    assert "e2e" in backend.list_sieve_scripts(ALICE)
    assert backend.get_sieve_script(ALICE, "e2e").strip() == "keep;"

    identifier = f"user={BOB}"
    backend.acl_set(ALICE, "INBOX", identifier, ["lookup", "read"])
    assert set(backend.acl_get(ALICE, "INBOX")[identifier]) == {"lookup", "read"}
    backend.acl_delete(ALICE, "INBOX", identifier)
    assert identifier not in backend.acl_get(ALICE, "INBOX")


def test_sending_limit():
    mailbox = Mailbox.objects.get(address="alice")
    mailbox.message_limit = 1
    mailbox.save()
    submit(587, ALICE, BOB, "last one")
    expect_refused(lambda: submit(587, ALICE, BOB, "x"), 450)


def test_mailbox_operations():
    home = Path(dovecot.get_dovecot_backend().get_user_home(BOB))
    assert home == Path("/srv/vmail/example.test/bob") and home.is_dir()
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
tests = [name for name in globals() if name.startswith("test_")]
for name in sys.argv[1:] or tests:
    try:
        globals()[name]()
    except Exception as error:
        failures += 1
        print(f"FAIL {name}: {type(error).__name__}: {error}", flush=True)
    else:
        print(f"ok   {name}", flush=True)
sys.exit(1 if failures else 0)
