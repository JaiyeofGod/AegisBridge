"""Exercise the non-interactive CI paths without starting Docker."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import deployment_smoke as smoke

import start


class LauncherTests(unittest.TestCase):
    def test_ci_uses_isolated_projects_and_noninteractive_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            demo = smoke.Stack("demo", Path(tmp))
            live = smoke.Stack("live", Path(tmp))
            self.assertNotEqual(demo.project, live.project)
            self.assertEqual(demo.filename, "compose.yaml")
            self.assertEqual(live.filename, "live.yaml")
            with patch.object(smoke.subprocess, "run") as run:
                with patch.dict(
                    "os.environ", {"LIVE_PASSWORD": "personal", "LIVE_FEEDS": "true"}
                ):
                    live.account("setup", {"password": "temporary"})
                args = run.call_args.args[0]
                self.assertIn(live.project, args)
                self.assertIn("-T", args)
                self.assertEqual(args[-2:], ["app.local_account", "setup"])
                self.assertNotIn("temporary", args)
                self.assertNotIn("LIVE_PASSWORD", run.call_args.kwargs["env"])
                self.assertNotIn("LIVE_FEEDS", run.call_args.kwargs["env"])
                self.assertEqual(
                    json.loads(run.call_args.kwargs["input"])["password"], "temporary"
                )

    def test_wazuh_check_uses_live_worker(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(start, "LIVE", Path(tmp) / "live"),
            patch.object(start.sys, "argv", ["start.py", "check-wazuh", "--mode", "live"]),
            patch.object(start.subprocess, "run") as run,
        ):
            start.initialize(start.LIVE)
            start.main()
            self.assertEqual(run.call_args.args[0][-6:], [
                "exec", "-T", "worker", "/app/apps/api/.venv/bin/python", "-m",
                "app.services.local_wazuh",
            ])
        with (
            patch.object(start.sys, "argv", ["start.py", "check-wazuh", "--mode", "demo"]),
            self.assertRaisesRegex(SystemExit, "Live workspace"),
        ):
            start.main()

    def test_offline_start_never_builds_or_pulls(self):
        for mode in ("live", "demo"):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmp,
                patch.object(start, "ROOT", Path(tmp)),
                patch.object(start, "LIVE", Path(tmp) / "live"),
                patch.object(start, "DEMO", Path(tmp) / "demo"),
                patch.object(start.sys, "argv", ["start.py", "--mode", mode, "--offline"]),
                patch.object(start.subprocess, "run", return_value=SimpleNamespace(stdout="ready")) as run,
                patch.object(start, "post_deploy") as verify,
            ):
                start.main()
                args = run.call_args_list[0].args[0]
                self.assertEqual(args[-6:], ["--no-build", "--pull", "never", "--wait", "--wait-timeout", "480"])
                self.assertNotIn("--build", args)
                verify.assert_called_once()

    def test_first_live_launch_still_requires_local_owner(self):
        with (
            patch.object(start.sys.stdin, "isatty", return_value=False),
            self.assertRaisesRegex(SystemExit, "interactive terminal"),
        ):
            start.account(lambda *args, **kwargs: SimpleNamespace(stdout="empty"))

    def test_existing_live_and_demo_run_post_deploy_without_prompts(self):
        for mode in ("live", "demo"):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmp,
                patch.object(start, "ROOT", Path(tmp)),
                patch.object(start, "LIVE", Path(tmp) / "live"),
                patch.object(start, "DEMO", Path(tmp) / "demo"),
                patch.object(start.sys, "argv", ["start.py", "--mode", mode]),
                patch.object(start.sys.stdin, "isatty", return_value=False),
                patch.object(
                    start.subprocess,
                    "run",
                    return_value=SimpleNamespace(stdout="ready"),
                ),
                patch.object(start, "post_deploy") as verify,
            ):
                start.main()
                self.assertEqual((Path(tmp) / "deploy/local/certs").is_dir(), mode == "live")
                verify.assert_called_once()
                self.assertEqual(verify.call_args.args[0], mode)
