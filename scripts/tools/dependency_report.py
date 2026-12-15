"""Generate the offline dependency inventory from the project locks and wheel metadata."""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from html import escape
from importlib.metadata import distribution
from pathlib import Path

import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs/reports/third-party-dependency-report.html"
Row = tuple[str, str, str, str]


def requirements(path: Path) -> Iterable[Requirement]:
    for line in path.read_text(encoding="utf-8").splitlines():
        spec = line.partition("#")[0].partition(" --hash=")[0].strip()
        if spec and not spec.startswith("-r "):
            yield Requirement(spec)


def wheel_license(name: str, version: str) -> str:
    dist = distribution(name)
    if dist.version != version:
        raise ValueError(f"{name} requires {version}, found {dist.version}. Install requirements-dev.txt.")
    metadata = dist.metadata
    if expression := metadata.get("License-Expression"):
        return expression
    license_text = metadata.get("License", "").strip()
    if license_text and len(license_text) <= 80 and license_text not in {"UNKNOWN", "Dual License"}:
        return license_text
    classifiers = [
        label.rsplit(" :: ", 1)[-1]
        for label in metadata.get_all("Classifier", [])
        if label.startswith("License :: OSI Approved :: ")
    ]
    return " / ".join(sorted(classifiers)) or "Review package notices"


def python_packages(backend: Path) -> list[Row]:
    (runtime_lock,) = (backend / "locks").glob("*/requirements-runtime.lock")
    locks = {
        "Runtime": runtime_lock,
        "DB tasks": runtime_lock.with_name("requirements-dbtasks.lock"),
        "Bootstrap": runtime_lock.with_name("requirements-pip.lock"),
        "Development": backend / "requirements-dev-constraints.txt",
        "Readiness": backend / "requirements-prod-readiness-audit-constraints.txt",
    }
    direct = {
        canonicalize_name(req.name)
        for file in ("requirements-runtime.txt", "requirements-db.txt", "requirements-dev.in")
        for req in requirements(backend / file)
    }
    scopes: dict[tuple[str, str], list[str]] = defaultdict(list)
    for scope, lock in locks.items():
        for req in requirements(lock):
            (pin,) = req.specifier
            if pin.operator != "==" or "*" in pin.version:
                raise ValueError(f"Expected an exact pin in {lock.name} for {req.name}")
            scopes[canonicalize_name(req.name), pin.version].append(scope)
    rows = []
    for (name, version), uses in scopes.items():
        relation = "Direct" if name in direct else "Tooling" if "Bootstrap" in uses else "Transitive"
        rows.append((name, version, relation + " · " + ", ".join(uses), wheel_license(name, version)))
    return sorted(rows)


def npm_packages(frontend: Path) -> list[Row]:
    manifest = json.loads((frontend / "package.json").read_text(encoding="utf-8"))
    packages = json.loads((frontend / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    direct: dict[str, str] = {}
    for group, scope in (("dependencies", "Runtime"), ("devDependencies", "Development")):
        if manifest[group] != packages[""][group]:
            raise ValueError(f"package.json and package-lock.json disagree on {group}")
        for name in manifest[group]:
            path = f"node_modules/{name}"
            if path not in packages:
                raise ValueError(f"Missing direct package {name} in package-lock.json")
            direct[path] = scope
    rows = set()
    for path, entry in packages.items():
        if not path:
            continue
        name = entry.get("name") or path.rsplit("node_modules/", 1)[-1]
        kind = "Direct" if path in direct else "Transitive"
        scope = direct.get(path, "Development" if entry.get("dev") else "Runtime")
        if entry.get("optional"):
            scope += " (optional)"
        rows.add((name, entry["version"], f"{kind} · {scope}", entry.get("license") or "Review package notices"))
    return sorted(rows)


def images(root: Path) -> list[tuple[str, str]]:
    rows = []
    for filename in ("backend/Dockerfile", "frontend/Dockerfile", "docker/redis/Dockerfile"):
        data = (root / filename).read_text(encoding="utf-8")
        for image in dict.fromkeys(re.findall(r"^FROM\s+(\S+)", data, re.MULTILINE)):
            if ":" in image:
                rows.append((filename, image))
    services = yaml.safe_load((root / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    rows.extend((f"docker-compose.yml · {name}", item["image"]) for name, item in services.items() if "image" in item)
    return rows


def table(headings: tuple[str, ...], rows: Iterable[tuple[str, ...]]) -> str:
    header = "".join(f'<th scope="col">{escape(title)}</th>' for title in headings)
    body = "\n".join(
        "<tr>" + "".join(f"<td>{escape(value)}</td>" for value in row) + "</tr>" for row in rows
    )
    return f"<table><thead><tr>{header}</tr></thead><tbody>\n{body}\n</tbody></table>"


def render(root: Path, as_of: date) -> str:
    python = python_packages(root / "backend")
    npm = npm_packages(root / "frontend")
    packages = python + npm
    headers = ("Package", "Locked version", "Use", "Declared license")
    sections = []
    for name, rows in (("Python", python), ("npm", npm)):
        for direct, label in ((True, "Direct dependencies"), (False, "Other locked dependencies")):
            selected = [row for row in rows if row[2].startswith("Direct") == direct]
            sections.append(f"<h2>{name} · {label} ({len(selected)})</h2>\n{table(headers, selected)}")
    direct_count = sum(r[2].startswith("Direct") for r in packages)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RiskHub · Third-party dependencies · {as_of}</title>
<style>
* {{ box-sizing: border-box }}
body {{ margin: 0 auto; padding: 2rem 5%; max-width: 90rem; color: #172f43; font: 16px/1.5 system-ui, sans-serif }}
header {{ border-top: 5px solid #177668; padding-top: 1.2rem }}
header p {{ color: #376354; font-weight: 600 }}
h1 {{ margin: .2rem 0; font-size: clamp(1.7rem, 4vw, 2.5rem); letter-spacing: -.03em }}
h2 {{ margin: 2rem 0 .7rem; font-size: 1.25rem }}
p {{ max-width: 82ch }}
table {{ width: 100%; border-collapse: collapse; table-layout: fixed; font-size: .88rem; text-align: left }}
th, td {{ padding: .6rem; border-bottom: 1px solid #dfe7ea; overflow-wrap: anywhere; vertical-align: top }}
th {{ color: #fff; background: #193d52 }}
td:first-child {{ font-weight: 600 }}
tr:nth-child(even) {{ background: #f3f7f8 }}
th:first-child {{ width: 29% }}
th:nth-child(2):not(:last-child) {{ width: 16% }}
th:nth-child(3) {{ width: 32% }}
section td:last-child {{ font: .82rem/1.55 ui-monospace, monospace }}
@media print {{ body {{ padding: 0 }} tr {{ break-inside: avoid }} h2 {{ break-after: avoid }} th {{ color: black }} }}
</style>
</head>
<body>
<header>
<p>RiskHub &nbsp; / &nbsp; Dependency inventory &nbsp; / &nbsp; <time>{as_of}</time></p>
<h1>Third-party dependencies</h1>
<p>{direct_count} direct dependencies · {len(python)} Python records · {len(npm)} npm records</p>
</header>
<p>Python versions come from the runtime, DB task, installer, development and readiness locks.
Licenses come from installed distributions matching those versions. npm versions and licenses
come from the frontend lockfile. Identical package, version, use and license records appear once.
Optional entries can target other platforms.</p>
<p>These are package declarations. Check upstream notices for distribution terms and use the
release SBOMs for shipped image contents, including operating system packages.</p>
<section>
<h2>Container sources</h2>
{table(("Source", "Image reference"), images(root))}
</section>
<h2>How RiskHub uses these dependencies</h2>
<p><strong>Application.</strong> Uvicorn serves the FastAPI application. Pydantic validates
requests and settings. SQLAlchemy and asyncpg connect to PostgreSQL, Alembic manages migrations,
and Redis holds shared security state. APScheduler runs background jobs.</p>
<p><strong>Identity.</strong> Entra installations use Microsoft sign-in and Graph directory
services. Native installations use local credentials, PyOTP for TOTP and authenticated SMTP
over TLS. The two methods have separate configuration and credentials.</p>
<p><strong>Operations.</strong> Prometheus collects metrics, structlog formats log events
and the optional OpenTelemetry HTTP exporter sends trace data to a configured OTLP endpoint.</p>
<p><strong>Browser.</strong> React renders the interface, TanStack Query manages API data,
i18next resolves English and Czech messages and Recharts draws charts. Node, Vite and
TypeScript build the static assets served by nginx.</p>
<p><strong>Verification.</strong> pytest exercises the Python application. Vitest and
Testing Library cover components. Playwright runs browser tests, including accessibility
checks with axe. Ruff, mypy, ESLint, Bandit and pip-audit support code and dependency reviews.</p>
{chr(10).join(sections)}
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True, help="Review date in YYYY-MM-DD format")
    parser.add_argument("--check", action="store_true", help="Fail if the saved report differs")
    args = parser.parse_args()
    content = render(ROOT, args.as_of)
    if args.check:
        if REPORT.read_text(encoding="utf-8") != content:
            raise SystemExit("The checked-in dependency report differs from the current locks or metadata.")
    else:
        REPORT.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()
