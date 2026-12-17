FROM debian:trixie-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates postfix postfix-pcre postfix-pgsql \
    && rm -rf /var/lib/apt/lists/*
COPY --chmod=644 main.cf master.cf anonymize_headers.pcre /etc/postfix/
COPY entrypoint.sh /

EXPOSE 25 465 587
ENTRYPOINT ["/entrypoint.sh"]
