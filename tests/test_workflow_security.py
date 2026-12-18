# SPDX-License-Identifier: Apache-2.0
"""Regression tests for shared workflows; no GitHub writes or real credentials."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"


def workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text())


def release_step(name):
    return next(step for step in workflow("release.lib.yaml")["jobs"]["release_tag"]["steps"]
                if step.get("name") == name)


class WorkflowSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cwd = Path(self.temp.name)
        self.bin = self.cwd / "bin"
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}",
                        GH_TOKEN="test-token-not-a-secret", version="v1.2.3",
                        VERSION="v1.2.3", IS_CLI="false",
                        GITHUB_ENV=str(self.cwd / "github-env"),
                        GH_LOG=str(self.cwd / "gh-log"), RELEASE_EXISTS="false",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

    def run_script(self, script, check=True, env=None):
        return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script],
                              cwd=self.cwd, env=env or self.env, text=True,
                              capture_output=True, check=check)

    def mock(self, name, source):
        path = self.bin / name
        path.write_text(source)
        path.chmod(0o755)

    def mock_gh(self):
        self.mock("gh", """#!/usr/bin/env python3
import json, os, sys
with open(os.environ['GH_LOG'], 'a') as log:
    log.write(json.dumps(sys.argv[1:]) + '\\n')
if sys.argv[1:3] == ['release', 'view']:
    sys.exit(0 if os.environ['RELEASE_EXISTS'] == 'true' else 1)
if os.environ.get('FAIL_CREATE') == 'true' and sys.argv[1:3] == ['release', 'create']:
    sys.exit(1)
""")

    def gh_calls(self):
        return [json.loads(line) for line in (self.cwd / "gh-log").read_text().splitlines()]

    def test_no_workflow_wide_write_permissions(self):
        for path in WORKFLOWS.glob("*.yaml"):
            data = yaml.safe_load(path.read_text())
            self.assertIn("permissions", data, path.name)
            permissions = data["permissions"]
            self.assertIsInstance(permissions, dict)
            self.assertNotIn("write", permissions.values(), path.name)

    def test_all_checkouts_disable_persisted_credentials(self):
        count = 0
        for path in WORKFLOWS.glob("*.yaml"):
            for job in yaml.safe_load(path.read_text())["jobs"].values():
                for step in job.get("steps", []):
                    if step.get("uses", "").startswith("actions/checkout@"):
                        count += 1
                        self.assertIs(step["with"]["persist-credentials"], False, path.name)
        self.assertGreater(count, 0)

    def test_app_permissions_match_actual_use(self):
        for name, job_name, permission in [
            ("publish.lib.yaml", "release_tag", "read"),
            ("release.lib.yaml", "release_tag", "write"),
            ("renovate-generate.lib.yaml", "generate", "write"),
        ]:
            steps = workflow(name)["jobs"][job_name]["steps"]
            token = next(step for step in steps
                         if step.get("uses", "").startswith("actions/create-github-app-token@"))
            self.assertEqual(token["with"]["permission-contents"], permission)

    def test_release_guard_and_read_only_github_token(self):
        job = workflow("release.lib.yaml")["jobs"]["release_tag"]
        self.assertEqual(job["if"], "github.event_name == 'push' && github.ref == 'refs/heads/main'")
        self.assertEqual(job["permissions"], {"contents": "read", "pull-requests": "read"})

    def test_cache_remains_configurable_and_enabled_by_default(self):
        # BaseLoader retains 'on' as a string, unlike YAML 1.1 SafeLoader.
        data = yaml.load((WORKFLOWS / "release.lib.yaml").read_text(), Loader=yaml.BaseLoader)
        option = data["on"]["workflow_call"]["inputs"]["go-cache"]
        self.assertEqual(option["default"], "true")
        self.assertEqual(option["type"], "boolean")
        self.assertEqual(release_step("Set up Go")["with"]["cache"], "${{ inputs.go-cache }}")

    def test_no_github_expression_is_inserted_in_run_source(self):
        for path in WORKFLOWS.glob("*.yaml"):
            for job in yaml.safe_load(path.read_text())["jobs"].values():
                for step in job.get("steps", []):
                    self.assertNotIn("${{", step.get("run", ""), path.name)

    def test_hostile_version_is_data_not_shell_code(self):
        self.env["version"] = '$(touch injected); "quoted"'
        result = self.run_script(release_step("Check if VERSION is already tagged")["run"])
        self.assertIn(self.env["version"], result.stdout)
        self.assertFalse((self.cwd / "injected").exists())
        result = self.run_script(release_step("Skip release if version is a dev version")["run"])
        self.assertIn(self.env["version"], result.stdout)
        self.assertFalse((self.cwd / "injected").exists())

    def test_existing_tag_sets_skip(self):
        self.run_script("git init -q; git -c user.name=Test -c user.email=test@example.com commit --allow-empty -qm initial; git tag v1.2.3")
        self.run_script(release_step("Check if VERSION is already tagged")["run"])
        self.assertIn("SKIP=true", (self.cwd / "github-env").read_text())

    def test_pushes_root_and_nested_module_tags_without_stored_credentials(self):
        remote = self.cwd / "remote.git"
        self.run_script(f'git init --bare -q "{remote}"; git init -q; git remote add origin "{remote}"; '
                        'git -c user.name=Test -c user.email=test@example.com commit --allow-empty -qm initial')
        self.mock("task", "#!/usr/bin/env bash\nprintf 'api lib\\n'\n")
        self.env.update(GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.com")
        self.run_script(release_step("Create Git tag")["run"])
        result = self.run_script(f'git --git-dir="{remote}" tag')
        self.assertEqual(set(result.stdout.splitlines()), {"v1.2.3", "api/v1.2.3", "lib/v1.2.3"})
        config = (self.cwd / ".git/config").read_text()
        self.assertNotIn("credential", config)
        self.assertNotIn(self.env["GH_TOKEN"], config)

    def test_temporary_git_helper_can_authenticate(self):
        script = release_step("Create Git tag")["run"]
        helper = next(line.strip() for line in script.splitlines() if "-c 'credential.helper=" in line)
        helper = helper.removesuffix("\\").rstrip()
        result = self.run_script("printf 'protocol=https\\nhost=github.com\\n\\n' | "
                                 f"git -c credential.helper= {helper} credential fill")
        self.assertIn("username=x-access-token", result.stdout)
        self.assertIn("password=test-token-not-a-secret", result.stdout)

    def test_creates_release_with_changelog_generated_notes_and_existing_tag(self):
        self.mock_gh()
        self.run_script(release_step("Create GitHub release")["run"])
        calls = self.gh_calls()
        create = next(call for call in calls if call[:2] == ["release", "create"])
        self.assertEqual(create[2], "v1.2.3")
        self.assertIn("--verify-tag", create)
        self.assertIn("--generate-notes", create)
        self.assertEqual(create[create.index("--notes-file") + 1], "./CHANGELOG.md")
        self.assertFalse(any(call[:2] == ["release", "upload"] for call in calls))

    def test_updates_existing_release_and_uploads_cli_assets(self):
        self.mock_gh()
        self.env.update(RELEASE_EXISTS="true", IS_CLI="true")
        artifacts = self.bin / "release"
        artifacts.mkdir()
        (artifacts / "artifact with spaces.tar.gz").touch()
        self.run_script(release_step("Create GitHub release")["run"])
        calls = self.gh_calls()
        edit = next(call for call in calls if call[:2] == ["release", "edit"])
        self.assertIn("--draft=false", edit)
        self.assertIn("--prerelease=false", edit)
        upload = next(call for call in calls if call[:2] == ["release", "upload"])
        self.assertIn("./bin/release/artifact with spaces.tar.gz", upload)
        self.assertIn("--clobber", upload)
        self.assertFalse(any(call[:2] == ["release", "create"] for call in calls))

    def test_cli_release_without_assets_does_not_upload_literal_glob(self):
        self.mock_gh()
        self.env["IS_CLI"] = "true"
        self.run_script(release_step("Create GitHub release")["run"])
        self.assertFalse(any(call[:2] == ["release", "upload"] for call in self.gh_calls()))

    def test_failed_release_creation_stops_before_upload(self):
        self.mock_gh()
        self.env.update(IS_CLI="true", FAIL_CREATE="true")
        result = self.run_script(release_step("Create GitHub release")["run"], check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(call[:2] == ["release", "upload"] for call in self.gh_calls()))


if __name__ == "__main__":
    unittest.main()
