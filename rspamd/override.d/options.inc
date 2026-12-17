# Not the Docker networks: messages from a client whose address is lost behind
# the Docker gateway would be trusted, and signed
local_addrs = ["127.0.0.0/8", "::1"];

dns {
  nameserver = ["{= env.DNS_SERVER =}"];
}

# Test messages: https://docs.rspamd.com/other/gtube_patterns/
gtube_patterns = "all";
