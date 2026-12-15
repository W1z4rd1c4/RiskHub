# docker/redis

## Purpose

The production Docker image runs as `10001:10001` on a pinned Redis 7.4 Alpine base.
The build upgrades Alpine packages before switching to the service account.
`entrypoint.sh` writes `redis.conf` from the protected `redis_password` file,
quoting the password so any one-line value survives Redis configuration parsing.

The image health check calls the same script with `--healthcheck`. It reads the
password file on each invocation and authenticates a local `PING` through
`REDISCLI_AUTH`. Only a successful command returning exactly `PONG` is healthy.
The probe keeps credentials out of arguments and logs and leaves the running
configuration untouched.

## Contents

- `Dockerfile`
- `entrypoint.sh`

## Notes

Keep this README updated when responsibilities or structure in this folder change.

