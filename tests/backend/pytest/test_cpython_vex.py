"""The backport record is only valid for a single verified image and binary."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "security"))

import cpython_vex

DIGEST = "1" * 64
IMAGE_ID = "sha256:" + DIGEST
REVIEWED = {
    "CVE-2025-15367",
    "CVE-2026-103995",
    "CVE-2026-107784",
    "CVE-2026-115559",
    "CVE-2026-115791",
    "CVE-2026-116566",
    "CVE-2026-124249",
    "CVE-2026-16052",
    "CVE-2026-19552",
}


@pytest.fixture
def inventory():
    return {
        "source": {
            "metadata": {"imageID": IMAGE_ID, "tags": ["riskhub-cpython:" + DIGEST]}
        },
        "artifacts": [
            {
                "name": "python",
                "type": "binary",
                "purl": "pkg:generic/python@3.13.18",
                "locations": [
                    {"path": "/usr/local/bin/python3.13"},
                    {"path": "/usr/local/lib/libpython3.13.so.1.0"},
                ],
            }
        ],
    }


@pytest.fixture
def run(monkeypatch):
    process = Mock(return_value=SimpleNamespace(stdout=json.dumps(sorted(REVIEWED))))
    monkeypatch.setattr(cpython_vex.process, "run", process)
    return process


@pytest.mark.parametrize("containerd", [False, True])
def test_openvex_requires_every_fix_and_scopes_it_to_the_verified_python(
    inventory, run, containerd
):
    if containerd:
        inventory["source"]["metadata"].update(
            imageID="sha256:" + "2" * 64, repoDigests=["riskhub-cpython@" + IMAGE_ID]
        )
    document = cpython_vex.verify(inventory, IMAGE_ID)
    run.assert_called_once()
    argv = run.call_args.args[0]
    assert argv[-3:] == [IMAGE_ID, "-IB", "-"]
    assert {"--network=none", "--read-only", "--pull=never", "--cap-drop=ALL"} <= set(
        argv
    )
    assert run.call_args.kwargs["check"] is True
    assert run.call_args.kwargs["input"] == cpython_vex.VERIFIER.read_bytes()
    statements = document["statements"]
    assert len(statements) == len(REVIEWED)
    assert {statement["vulnerability"]["name"] for statement in statements} == REVIEWED
    for statement in statements:
        assert statement["status"] == "fixed"
        assert statement["products"] == [
            {
                "@id": "pkg:oci/riskhub-cpython?tag=" + DIGEST,
                "subcomponents": [{"@id": "pkg:generic/python@3.13.18"}],
            }
        ]
        assert "https://github.com/python/cpython/commit/" in statement["status_notes"]


@pytest.mark.parametrize(
    "change", ["image", "tag", "binary", "version", "location", "duplicate"]
)
def test_openvex_rejects_inventory_drift_before_running_the_image(
    inventory, run, change
):
    metadata = inventory["source"]["metadata"]
    binaries = inventory["artifacts"]
    if change == "image":
        metadata["imageID"] = "sha256:" + "2" * 64
    elif change == "tag":
        metadata["tags"] = ["riskhub-backend:scan"]
    elif change == "binary":
        binaries.clear()
    elif change == "version":
        binaries[0]["purl"] = "pkg:generic/python@3.13.19"
    elif change == "location":
        binaries[0]["locations"].append({"path": "/opt/other/python"})
    else:
        binaries.append(binaries[0])
    with pytest.raises(ValueError):
        cpython_vex.verify(inventory, IMAGE_ID)
    run.assert_not_called()


def test_no_openvex_when_one_regression_is_missing_or_fails(inventory, run):
    run.return_value.stdout = json.dumps(sorted(REVIEWED)[1:])
    with pytest.raises(ValueError, match="Incomplete"):
        cpython_vex.verify(inventory, IMAGE_ID)
    run.side_effect = cpython_vex.process.CalledProcessError(1, ["docker"])
    with pytest.raises(cpython_vex.process.CalledProcessError):
        cpython_vex.verify(inventory, IMAGE_ID)
