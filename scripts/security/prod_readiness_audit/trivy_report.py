"""Keep image identity and every Trivy result without publishing raw build inputs."""

from __future__ import annotations

import json
import sys


def main() -> int:
    try:
        report = json.load(sys.stdin)
    except (ValueError, UnicodeError):
        print("Trivy did not produce JSON", file=sys.stderr)
        return 1
    if (
        not isinstance(report, dict)
        or not isinstance(report.get("Metadata"), dict)
        or not isinstance(report.get("Results"), list)
        or not all(isinstance(item, dict) for item in report["Results"])
    ):
        print("Incomplete Trivy image report", file=sys.stderr)
        return 1

    # ImageConfig duplicates the build command history and environment, including
    # upstream public signing fingerprints. Trivy scans these before this step.
    # Keep ImageID, digests, OS and all Results (including any secret findings).
    report["Metadata"].pop("ImageConfig", None)
    json.dump(report, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
