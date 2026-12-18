# rspamc in the container, and Dovecot, which shares the volume of the socket
bind_socket = "127.0.0.1:11334";
bind_socket = "/run/rspamd/controller.sock";
