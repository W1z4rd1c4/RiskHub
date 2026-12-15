# scripts/security/prod_readiness_audit

## Purpose

Folder for `scripts/security/prod_readiness_audit` implementation assets.

## Contents

- `__init__.py`
- `__pycache__/`
- `artifacts.py`
- `audit_inputs.py`
- `cli.py`
- `commands.py`
- `native_operator.py`
- `phases.py`
- `run_state.py`
- `scoring.py`

## Notes

Run the full audit on a disposable Linux Docker host. It owns the managed
RiskHub container names, service network and data volumes for the duration of
the audit. The native operator uses the local Docker socket and host networking
to run the installer as root inside a temporary DB tasks container. It installs
Bash, curl, Docker CLI, nginx and OpenSSL from the Alpine repositories.

The native phase uses a fresh database in the PostgreSQL fixture. It keeps
generated credentials, TLS keys and enrollment handoffs in a run-labelled Docker
volume outside the evidence tree. The volume uses its daemon mount path inside
the operator so the installer can bind individual files into candidate containers.
Final cleanup stops the services, removes the operator by container ID and checks
the volume label before deleting the volume. If cleanup is interrupted, retire
the disposable host and its storage. Never upload the volume as evidence.
