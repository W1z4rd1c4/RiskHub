# Releasing RiskHub

> **Last Updated**: 2026-12-14
> **Audience**: Maintainers, operators

This runbook documents the tagged release flow for RiskHub.

## Release Model

- Tags are the release source of truth.
- Expected tag format: `v<semver>` (example: `v1.2.3`).
- The GitHub Actions release workflow builds:
  - GHCR images for backend, backend-db, frontend, and redis
  - `riskhub-linux-<version>.tar.gz`
- Release publication is blocked unless parity is `GO`.
- Parity evidence includes one status per identity deployment-method lane
  ([ADR-019](../adr/ADR-019-separate-identity-deployment-methods.md) section 5). Release
  notes cite the lane table from the parity report and disclose every
  `SKIPPED_BY_OWNER` lane as omitted, not verified.
- Before the audit, the Release Parity Gate runs `make -f scripts/Makefile
  identity-negative-network` against disposable PostgreSQL/Redis services. It builds
  the backend runtime and DB-task images, runs them inside an iptables-confined Docker
  network (passwordless `sudo -n iptables` on the runner) and writes
  `tests/results/identity-negative-network/custom-docker-{required,optional}.json`
  for the candidate commit; without them the mandatory native Docker lanes are
  `INFRA_BLOCKED` and parity is not `GO`.

## Required Inputs Before Tagging

- `CHANGELOG.md` contains a top-level section matching the exact release tag.
  - Example: `## v1.2.3`
- Release notes in that section are ready to publish as the GitHub Release body.
- The release candidate has passed:
  - release parity
  - smoke verification for the intended deployment target
  - any schema-sensitive Postgres verification needed for the release

## Release Workflow

1. Update `CHANGELOG.md`
   - Move completed work from `Unreleased` into a new section matching the target tag.
2. Create and push the tag
   - Example: `git tag v1.2.3 && git push origin v1.2.3`
3. GitHub Actions `release.yml` runs
   - runs the native negative-network lanes, then validates parity
   - builds and pushes versioned GHCR images
   - builds and verifies the linux bundle
   - publishes the GitHub Release using the matching changelog section
4. Operators consume release assets
   - Docker: image refs derived from the tag
   - Linux: `riskhub-linux-<version>.tar.gz`

## Failure Conditions

- No matching changelog section for the tag
- Release parity decision is not `GO`
- Linux bundle verification fails
- GHCR image build or push fails

## Operator Notes

- `docs/deployment/README.md` is the deployment entrypoint.
- `docs/deployment/production.md` remains the install/upgrade runbook.
- Linux operators should retain the generated bundle and deployment metadata for rollback and audit context.
