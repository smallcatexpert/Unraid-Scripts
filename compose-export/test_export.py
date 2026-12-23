"""Exercise approval with temporary projects, a local scanner and no Git access."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class ExportTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.env = dict(os.environ, PATH=f"{self.work}:{os.environ['PATH']}",
                        COMPOSE_EXPORT_REPO="git@github.com:example/private.git",
                        SCANNER=str(root / "check_compose.py"))
        for name in ("alpha", "beta-2"):
            (self.work / name).mkdir()
            (self.work / name / "docker-compose.yml").write_text("services: {}\n")
        self.source = self.work / "beta-2/docker-compose.yml"
        script = (root / "export.sh").read_text()
        script = script.replace("projects=/boot/config/plugins/compose.manager/projects", "projects=$state")
        script = script.replace("notify=/usr/local/emhttp/webGui/scripts/notify", "notify=true")
        (self.work / "export.sh").write_text(script)
        for name, code in {
            "docker": """set -eu
for arg in "$@"; do
    case "$arg" in
        type=bind,src=*) dir=${arg#*src=}; cd "${dir%%,*}"; exec python3 "$SCANNER" --export ;;
    esac
done
exit 2""",
            "git": 'echo "Git reached" >&2; exit 42',
        }.items():
            tool = self.work / name
            tool.write_text("#!/bin/bash\n" + code + "\n")
            tool.chmod(0o700)

    def invoke(self, mode, *projects):
        return subprocess.run(["bash", "export.sh", mode, *(projects or ("alpha", "beta-2"))],
                              env=self.env, cwd=self.work, text=True, capture_output=True)

    def test_approval_binds_destination_and_contents(self):
        self.assertIn("Approval required", self.invoke("sync").stderr)
        self.assertEqual(self.invoke("approve").returncode, 0)
        self.assertIn("Git reached", self.invoke("sync").stderr)
        self.env["COMPOSE_EXPORT_REPO"] = "git@github.com:example/other.git"
        self.assertIn("Approval required for destination", self.invoke("sync").stderr)
        self.env["COMPOSE_EXPORT_REPO"] = "git@github.com:example/private.git"
        self.source.write_text("services: {demo: {image: example}}\n")
        self.assertIn("Approval required for beta-2.yaml", self.invoke("sync").stderr)

    def test_blocked_files(self):
        for content in ("password: fixture-value", "services: ["):
            self.source.write_text(content)
            result = self.invoke("approve")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("beta-2.yaml:", result.stderr)
            self.assertNotIn("fixture-value", result.stderr + result.stdout)
            self.assertFalse((self.work / "approved.sha256").exists())

    def test_project_names(self):
        for names in (("../alpha",), ("alpha", "alpha"), ("absent",)):
            self.assertNotEqual(self.invoke("approve", *names).returncode, 0)
