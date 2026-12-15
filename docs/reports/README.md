# Dependency reports

The [third-party inventory](./third-party-dependency-report.html) records
locked versions, declared licenses, dependency scopes and container sources.
For deployed image contents and operating system packages, consult the SBOMs
produced for that release.

## Refresh the inventory

Use a Linux Python 3.13 environment with `backend/requirements-dev.txt`
installed. From the repository root, supply the review date in both commands.

```bash
python3 scripts/tools/dependency_report.py --as-of 2026-12-15
python3 scripts/tools/dependency_report.py --as-of 2026-12-15 --check
```

The generator works offline. It verifies installed Python metadata against
the runtime, DB task, installer, development and readiness locks and checks
the frontend manifest against its lockfile. Review changes in the HTML
alongside the dependency update. Package license declarations may require
additional notices from upstream.

Back to the [documentation tree](../DOCUMENTATION_TREE.md).
