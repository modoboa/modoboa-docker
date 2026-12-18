"""Parameters of Modoboa that depend on this stack. Run by the init service.

Only missing values are set: administrators can change them afterwards.
"""

import os

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "instance.settings")
django.setup()

from django.conf import settings  # noqa: E402

from modoboa.core.models import LocalConfig  # noqa: E402

PARAMETERS = {
    "core": {"sender_address": f"noreply@{settings.MODOBOA_HOSTNAME}"},
    "admin": {
        "handle_mailboxes": True,
        "account_auto_removal": True,
        "dkim_keys_storage_dir": "/var/lib/dkim",
    },
    "rspamd": {
        "key_map_path": "/var/lib/dkim/keys.path.map",
        "selector_map_path": "/var/lib/dkim/selectors.path.map",
        # The dashboard is not published
        "rspamd_dashboard_location": "",
    },
    "webmail": {
        "imap_server": "dovecot",
        "imap_port": 993,
        "imap_secured": True,
        # Port of Postfix reserved for Modoboa
        "smtp_server": "postfix",
        "smtp_port": 10025,
        "smtp_authentication": True,
        "scheduling_smtp_server": "postfix",
        "scheduling_smtp_port": 10025,
    },
    "sievefilters": {"server": "dovecot", "starttls": True},
    "maillog": {
        "logfile": "/var/log/postfix/mail.log",
        "rrd_rootdir": "/var/lib/modoboa/rrd",
    },
    "calendars": {
        "server_location": f"https://{settings.MODOBOA_HOSTNAME}/radicale/",
        # Radicale asks the API instead
        "rights_file_path": "/dev/null",
    },
}

config = LocalConfig.objects.get()
for app, values in PARAMETERS.items():
    config._parameters[app] = {**values, **config._parameters.get(app, {})}
config.save()
