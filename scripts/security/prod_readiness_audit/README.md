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
- `docker_storage.py`
- `native_evidence.py`
- `native_operator.py`
- `phases.py`
- `run_state.py`
- `scoring.py`
- `trivy_report.py`

## Notes

Trivy scans the filesystem and image configuration before the report is saved.
The audit retains image identity, operating system, digests and every finding.
It omits raw image environment values and build commands from uploaded artifacts.
The full-tree Gitleaks check includes generated reports and redacts matched values.
Both gates fail on scanner errors.

Run the full audit on a disposable Linux Docker host. A preflight guard refuses
existing RiskHub service containers, this run's database or registry names,
the fixed `riskhub-network` network, and
existing `riskhub-redis-data` or `riskhub-backend-logs` volumes. It reserves both
volumes with run and method labels and verifies the labels before removing them
between methods and at cleanup. The service network can survive the run. Retire
the disposable host and storage after the audit, including any interrupted run.

The native operator uses the local Docker socket and host networking
to run the installer as root inside a temporary DB tasks container. It installs
Bash, curl, Docker CLI, nginx and OpenSSL from the Alpine repositories.

The native phase uses a fresh database in the PostgreSQL fixture. It keeps
generated credentials, TLS keys and enrollment handoffs in a run-labelled Docker
volume outside the evidence tree. The volume uses its daemon mount path inside
the operator so the installer can bind individual files into candidate containers.
Final cleanup stops the services, removes the operator by container ID and checks
the volume label before deleting the volume. Never upload the volume as evidence.

The Redis upgrade build carries a test-only image label so the digest changes
while the persistence format stays compatible. An expiring synthetic value
must survive upgrade and rollback. The final probe reads and removes it.
