"""Exercise the release file check with fresh and reused package selections."""

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import yaml

from cutline import __version__


class TestReleasePackages(unittest.TestCase):
    def test_tag_and_reused_run_publish_the_same_packages_without_the_native_dll(self):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/release.yml"
        jobs = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
        steps = jobs["publish"]["steps"]
        pattern, = (step["with"]["pattern"] for step in steps
                    if step.get("uses", "").startswith("actions/download-artifact@"))
        reuse, = (step["run"] for step in steps if "gh run download" in step.get("run", ""))
        check, = (step["run"] for step in steps if "Missing dist/" in step.get("run", ""))
        uploads = {step["with"]["name"]: step["with"]["path"] for job in jobs.values() for step in job.get("steps", ())
                   if step.get("uses", "").startswith("actions/upload-artifact@")}
        self.assertIn("rpm", jobs["publish"]["needs"])
        self.assertRegex(pattern, r"^\{[a-z,-]+\}$")
        for names in (pattern[1:-1].split(","), re.findall(r"--name ([a-z-]+)", reuse)):
            with self.subTest(names=names), tempfile.TemporaryDirectory() as folder:
                self.assertCountEqual(names, ["linux", "flatpak", "rpm", "windows"])
                dist = Path(folder) / "dist"
                dist.mkdir()
                for name in names:
                    (dist / Path(uploads[name]).name.replace("*", __version__)).touch()

                def validate():
                    return subprocess.run(["bash", "-e", "-c", check], cwd=folder, capture_output=True, text=True,
                                          env={**os.environ, "GITHUB_REF_NAME": f"v{__version__}"})

                result = validate()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                rpm, = dist.glob("*.rpm")
                rpm.rename(rpm.with_suffix(".dll"))
                self.assertNotEqual(validate().returncode, 0)
