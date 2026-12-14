# _directory_identity

## Purpose

Directory identity normalization and lifecycle decisions shared by SSO, directory import, deprovision, and access workflows.

## Public Surface

`__init__.py` declares the caller-facing names once in `CALLER_EXPORTS`
(with `CALLER_ROLES` for the one HTTP adapter). Callers import only those
names, from the package root; `lifecycle.py` is package-private and may move.
