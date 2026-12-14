# docker/redis

## Purpose

Redis image assets for the production Docker target: `entrypoint.sh` writes `redis.conf` from the protected `redis_password` file, quoting the password so any one-line value survives redis-server config parsing.

## Contents

- `Dockerfile`
- `entrypoint.sh`

## Notes

Keep this README updated when responsibilities or structure in this folder change.

