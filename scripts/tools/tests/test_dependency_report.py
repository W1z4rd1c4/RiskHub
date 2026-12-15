"""Offline regression checks for the checked-in dependency report."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.tools import dependency_report as report


class DependencyReportTests(unittest.TestCase):
    def test_hashes_include_directives_comments_and_extras(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "requirements.txt"
            path.write_text(
                "-r requirements-runtime.txt\n"
                "uvicorn[standard]==0.56.0 --hash=sha256:0123\n"
                "PyJWT[crypto]>=2.0  # include cryptography\n",
                encoding="utf-8",
            )
            self.assertEqual(
                [str(req) for req in report.requirements(path)],
                ["uvicorn[standard]==0.56.0", "PyJWT[crypto]>=2.0"],
            )

    def test_wheel_metadata_must_match_the_lock(self):
        wheel = SimpleNamespace(version="1.0", metadata={"License-Expression": "MIT"})
        with patch.object(report, "distribution", return_value=wheel):
            self.assertEqual(report.wheel_license("example", "1.0"), "MIT")
            with self.assertRaisesRegex(ValueError, "requires 2.0, found 1.0"):
                report.wheel_license("example", "2.0")

    def test_nested_packages_are_classified_by_install_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            frontend = Path(tmp)
            manifest = {"dependencies": {"@org/lib": "^2"}, "devDependencies": {}}
            packages = {
                "": manifest,
                "node_modules/@org/lib": {"version": "2.1", "license": "MIT"},
                "node_modules/tool/node_modules/@org/lib": {
                    "version": "1.0", "dev": True, "optional": True, "license": "ISC"
                },
            }
            (frontend / "package-lock.json").write_text(json.dumps({"packages": packages}), encoding="utf-8")
            package = frontend / "package.json"
            package.write_text(json.dumps(manifest), encoding="utf-8")
            self.assertEqual(
                report.npm_packages(frontend),
                [
                    ("@org/lib", "1.0", "Transitive · Development (optional)", "ISC"),
                    ("@org/lib", "2.1", "Direct · Runtime", "MIT"),
                ],
            )
            manifest["dependencies"]["@org/lib"] = "^3"
            package.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "disagree on dependencies"):
                report.npm_packages(frontend)

    def test_package_metadata_is_escaped_in_html(self):
        html = report.table(("License",), [("<script> & text",)])
        self.assertIn("&lt;script&gt; &amp; text", html)
        self.assertNotIn("<script>", html)
