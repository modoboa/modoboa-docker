require "fileinto";

# Header added by rspamd
if header :is "X-Spam" "Yes" {
    fileinto "Junk";
}
