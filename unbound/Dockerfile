FROM debian:trixie-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends dns-root-data unbound \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /etc/unbound/local.d
COPY unbound.conf /etc/unbound/

EXPOSE 53/udp 53/tcp
CMD ["unbound", "-d"]
