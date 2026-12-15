FROM redis:7.4-alpine@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe

RUN apk upgrade --no-cache && \
    addgroup -S -g 10001 riskhub && adduser -S -D -u 10001 -G riskhub riskhub
COPY --chmod=755 entrypoint.sh /usr/local/bin/riskhub-redis-entrypoint.sh
RUN mkdir -p /run/riskhub /data && chown -R 10001:10001 /run/riskhub /data

USER 10001:10001

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 CMD ["/usr/local/bin/riskhub-redis-entrypoint.sh", "--healthcheck"]

ENTRYPOINT ["/usr/local/bin/riskhub-redis-entrypoint.sh"]
