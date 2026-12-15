# Shared command-line safeguards

The installer, CI helpers and readiness audits use this standard-library package.
Keep it alongside the scripts in release bundles and isolated test copies.

- Use `process.run` or `process.check_output` with a list of arguments. Bare program
  names are resolved using absolute PATH entries only. Explicit program paths
  retain virtual environment symlinks. The launch API accepts no shell, executable
  or pre-execution callback overrides.
- Only the existing readiness and release audit plans use Bash command strings.
  Pass caller data as arguments and quote values when composing a reviewed Bash plan.
  Use `spawn_audit_component` for components requiring process-group cleanup.
- Use `http.open_http` with a timeout. It accepts HTTP(S), uses the default TLS
  trust store and surfaces redirects as HTTP errors. Callers must select the
  intended endpoint and protect data sent to it.

## Bandit review

Bandit reports the subprocess import (B404) and both launches (B603) even with
validated argument lists. These three line-specific exceptions are confined to
`process.py`. The only other non-test exception is B311 in the seeded historical
demo generator, whose sequence is fixed for reproducibility. Never use that
generator for credentials. The review owner is the RiskHub maintainer. Recheck
on changes to these lines, at Bandit upgrades and by 2027-03-15.

Run the wider scan from a clean checkout with the backend development tools
installed. Add `--ignore-nosec` to see the reviewed lines.

```sh
bandit -r -x ./tests,./scripts/tools/tests .
```
