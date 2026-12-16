"""Issue OpenVEX fixed records only for a tested, content-addressed image."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from riskhub_tools import process

VERIFIER = Path(__file__).resolve().parents[2] / "backend/security/verify_cpython.py"
PYTHON = "/usr/local/bin/python3.13"
PURL = "pkg:generic/python@3.13.18"
# Each statement requires the corresponding regression to run and pass.
FIXES = {
    "CVE-2025-15367": "b234a2b67539f787e191d2ef19a7cbdce32874e7",
    "CVE-2026-103995": "950b3787b3a63e9d1175c456c22a63f0b0e5df0d",
    "CVE-2026-107784": "0f15713e237d478862c0e948882fba8defd9ca4b",
    "CVE-2026-115559": "ffe572873595c6d12c9d96a6a0b0363f497432c4",
    "CVE-2026-115791": "cf8df7df7f0fe282d98828878547034230dd0c81",
    "CVE-2026-116566": "ce7576dd2e92016a16a4b3dd7be06b6131a67524",
    "CVE-2026-124249": "56d893d8d44b75f2bd70d41d4a943346247d4603",
    "CVE-2026-16052": "b502bf03a8ad97dd4a146c77b475073f6678b5ba",
    "CVE-2026-19552": "8dde46eaa6baf5f027a7234845b20d50b509624e",
}


def verify(sbom: dict, image_id: str) -> dict:
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise ValueError("Expected the immutable Docker image ID")
    # Local Docker builds may lack registry digests. The extra tag carries the
    # full ID into Syft's product identifiers, which Grype uses for VEX matching.
    digest = image_id.split(":")[1]
    metadata = sbom["source"]["metadata"]
    if f"riskhub-cpython:{digest}" not in metadata["tags"]:
        raise ValueError("Syft did not inventory the tagged image")
    # Classic Docker uses the config hash. The containerd store may identify
    # a local multi-platform image by its manifest/index digest instead.
    if image_id != metadata["imageID"] and not any(
        ref.endswith("@" + image_id) for ref in metadata.get("repoDigests") or []
    ):
        raise ValueError("Image ID does not match the Syft inventory")
    binaries = [
        p for p in sbom["artifacts"] if p["name"] == "python" and p["type"] == "binary"
    ]
    if len(binaries) != 1 or binaries[0]["purl"] != PURL:
        raise ValueError("Expected exactly the reviewed CPython version in the SBOM")
    paths = [location["path"] for location in binaries[0]["locations"]]
    if sorted(paths) != [PYTHON, "/usr/local/lib/libpython3.13.so.1.0"]:
        raise ValueError("Unreviewed CPython executable in the SBOM")

    result = process.run(
        [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--entrypoint",
            PYTHON,
            "-i",
            image_id,
            "-IB",
            "-",
        ],
        input=VERIFIER.read_bytes(),
        stdout=process.PIPE,
        check=True,
        timeout=120,
    )
    if json.loads(result.stdout) != sorted(FIXES):
        raise ValueError("Incomplete CPython fix verification")

    product = {
        "@id": f"pkg:oci/riskhub-cpython?tag={digest}",
        "subcomponents": [{"@id": PURL}],
    }
    return {
        "@context": "https://openvex.dev/ns/v0.2.0",
        "@id": f"urn:riskhub:cpython:{image_id}",
        "author": "RiskHub container security checks",
        "timestamp": datetime.now(UTC).isoformat(),
        "version": 1,
        "statements": [
            {
                "vulnerability": {"name": cve},
                "products": [product],
                "status": "fixed",
                "status_notes": f"Regression passed on {image_id}. Backport of https://github.com/python/cpython/commit/{commit}",
            }
            for cve, commit in FIXES.items()
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image_id")
    parser.add_argument("sbom", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    proof = verify(json.loads(args.sbom.read_bytes()), args.image_id)
    args.output.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
