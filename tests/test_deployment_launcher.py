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
                patch.object(start, "LocalDocker", return_value=SimpleNamespace(
                    command=["docker", "--host", "unix:///var/run/docker.sock"], env={})),
                patch.object(start.subprocess, "run", return_value=SimpleNamespace(stdout="ready")) as run,
                patch.object(start, "post_deploy") as verify,
                patch.object(start, "verify_offline_config") as guard,
            ):
                start.main()
                guard.assert_called_once()
                args = run.call_args_list[0].args[0]
                self.assertEqual(args[-6:], ["--no-build", "--pull", "never", "--wait", "--wait-timeout", "480"])
                self.assertNotIn("--build", args)
                self.assertEqual(args[:3], ["docker", "--host", "unix:///var/run/docker.sock"])
                verify.assert_called_once()

    def test_offline_start_rejects_egress_settings(self):
        for settings in ("LIVE_FEEDS=true", "LIVE_WAZUH=true"):
            with (
                self.subTest(settings=settings),
                tempfile.TemporaryDirectory() as tmp,
                patch.object(start, "LIVE", Path(tmp) / "live"),
                patch.object(start.sys, "argv", ["start.py", "--mode", "live", "--offline"]),
                patch.object(start, "LocalDocker", return_value=SimpleNamespace(
                    command=["docker", "--host", "unix:///var/run/docker.sock"], env={})),
                patch.object(start.subprocess, "run") as run,
                self.assertRaisesRegex(SystemExit, "disabled public feeds"),
            ):
                start.LIVE.write_text(settings + "\n")
                start.main()
            run.assert_not_called()

    def test_offline_start_refuses_remote_context_before_creating_secrets(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(start, "LIVE", Path(tmp) / "live"),
            patch.object(start.sys, "argv", ["start.py", "--mode", "live", "--offline"]),
            patch.object(start, "LocalDocker", side_effect=ValueError("remote")),
            self.assertRaisesRegex(SystemExit, "verified local Docker context"),
        ):
            try:
                start.main()
            finally:
                self.assertFalse(start.LIVE.exists())

    def test_effective_offline_config_rejects_quoted_and_external_settings(self):
        from copy import deepcopy
        from unittest.mock import Mock
        env = {"VULNERABILITY_SYNC_ENABLED": "false", "THREAT_INTEL_SYNC_ENABLED": "false",
               "WAZUH_ENABLED": "false", "LOCAL_MANAGER": ""}
        base = {"networks": {"default": {"internal": True}},
                "services": {key: {"environment": dict(env)}
                             for key in ("api", "worker", "scheduler")}}
        docker = Mock()
        def verify(config, managed=False):
            run = Mock(return_value=SimpleNamespace(stdout=json.dumps(config)))
            start.verify_offline_config("live", run, docker, managed)
            run.assert_called_once_with(["config", "--format", "json"], capture_output=True)
        verify(base)
        for key, value in (
            ("VULNERABILITY_SYNC_ENABLED", "true"),
            ("THREAT_INTEL_SYNC_ENABLED", "true"),
            ("WAZUH_ENABLED", "true"),
            ("LOCAL_MANAGER", "https://external.invalid"),
        ):
            cfg = deepcopy(base)
            cfg["services"]["worker"]["environment"][key] = value
            with self.assertRaisesRegex(SystemExit, "Offline startup refused"):
                verify(cfg)
        cfg = deepcopy(base)
        cfg["networks"]["default"]["internal"] = False
        with self.assertRaisesRegex(SystemExit, "Offline startup refused"):
            verify(cfg)
        cfg = deepcopy(base)
        for service in cfg["services"].values():
            service["environment"].update(WAZUH_ENABLED="true", WAZUH_VERIFY_TLS="true",
                                           WAZUH_INDEXER_URL="https://wazuh.indexer:9200")
        docker.run.return_value = json.dumps([{"Internal": True, "Labels": {"aegisbridge.managed": "true"}}])
        verify(cfg, True)
        cfg["services"]["worker"]["environment"]["WAZUH_INDEXER_URL"] = "https://external.invalid"
        with self.assertRaisesRegex(SystemExit, "Offline startup refused"):
            verify(cfg, True)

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
