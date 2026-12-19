FROM python:3.15-slim

RUN pip install --no-cache-dir --root-user-action=ignore \
        Radicale==3.9.3 \
        radicale-modoboa-auth-oauth2==1.0.0 \
        radicale-modoboa-rights==1.0.1 \
    && useradd --uid 1000 --shell /usr/sbin/nologin radicale
COPY config entrypoint.sh /

USER radicale
EXPOSE 5232
ENTRYPOINT ["/entrypoint.sh"]
