require ["vnd.dovecot.pipe", "copy", "imapsieve", "environment", "variables"];

# Deleted spam is not ham
if environment :matches "imap.mailbox" "*" {
    if string "${1}" "Trash" {
        stop;
    }
}

pipe :copy "rspamd-learn" ["ham"];
