"""Disposable tests for opt-in Wazuh provisioning (no Docker or network)."""
import subprocess
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start
from deploy.local import wazuh

UPSTREAM_COMPOSE = """services:
  wazuh.manager:
    restart: always
    ports:
      - "1514:1514"
      - "1515:1515"
      - "514:514/udp"
      - "55000:55000"
    environment:
      - INDEXER_PASSWORD=SecretPassword
      - API_PASSWORD=MyS3cr37P450r.*-
  wazuh.indexer:
    restart: always
    ports:
      - "9200:9200"
  wazuh.dashboard:
    restart: always
    ports:
      - 443:5601
    environment:
      - INDEXER_PASSWORD=SecretPassword
      - API_PASSWORD=MyS3cr37P450r.*-
      - DASHBOARD_PASSWORD=kibanaserver
"""

class ManagedWazuhTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("openssl") and shutil.which("bash"), "OpenSSL and Bash required")
    def test_strict_certificates_preserve_keys_and_pass_hostname_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp) / "old", Path(tmp) / "new"
            old.mkdir()
            new.mkdir()

            def openssl(*args):
                return subprocess.run(["openssl", *map(str, args)], check=True, capture_output=True).stdout

            openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", old / "root-ca.key", "-out", old / "root-ca.pem",
                    "-subj", "/C=US/O=Wazuh/CN=Test CA", "-days", "2")
            for name in ("admin", "wazuh.indexer", "wazuh.manager", "wazuh.dashboard"):
                csr = old / (name + ".csr")
                openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", old / (name + "-key.pem"),
                        "-out", csr, "-subj", "/C=US/O=Wazuh/CN=" + name)
                openssl("x509", "-req", "-in", csr, "-CA", old / "root-ca.pem", "-CAkey",
                        old / "root-ca.key", "-set_serial", "1", "-days", "1", "-out", old / (name + ".pem"))
            keys = {p.name: p.read_bytes() for p in old.glob("*key*")}
            subprocess.run(["bash", "-ec", wazuh.STRICT_CERTS + '\n' + 'stage_strict_certs "$1" "$2"',
                            "test-certs", str(old), str(new)], check=True, capture_output=True)
            self.assertEqual(keys, {p.name: p.read_bytes() for p in old.glob("*key*")})
            self.assertEqual((new / "root-ca.pem").read_bytes(), (new / "root-ca-manager.pem").read_bytes())
            for name in ("root-ca", "admin", "wazuh.indexer", "wazuh.manager", "wazuh.dashboard"):
                self.assertEqual(openssl("x509", "-in", old / (name + ".pem"), "-pubkey", "-noout"),
                                 openssl("x509", "-in", new / (name + ".pem"), "-pubkey", "-noout"))
            openssl("verify", "-x509_strict", "-verify_hostname", "wazuh.indexer", "-CAfile",
                    new / "root-ca.pem", new / "wazuh.indexer.pem")
            with self.assertRaises(subprocess.CalledProcessError):
                openssl("verify", "-x509_strict", "-verify_hostname", "wrong.example", "-CAfile",
                        new / "root-ca.pem", new / "wazuh.indexer.pem")

    def test_hash_uses_bundled_jdk_and_keeps_password_out_of_arguments(self):
        disposable = "disposable-only"
        sample_hash = "$2y$12$" + "a" * 53
        with patch.object(wazuh, "run", return_value=SimpleNamespace(stdout=sample_hash)) as run:
            self.assertEqual(wazuh.bcrypt(disposable), sample_hash)
            args = run.call_args.args[0]
            self.assertIn("JAVA_HOME=/usr/share/wazuh-indexer/jdk", args)
            self.assertIn("OPENSEARCH_JAVA_HOME=/usr/share/wazuh-indexer/jdk", args)
            self.assertIn("--network", args)
            self.assertIn("none", args)
            self.assertNotIn(disposable, " ".join(args))
            self.assertEqual(run.call_args.kwargs["env"]["AEGIS_HASH_PASSWORD"], disposable)
            self.assertTrue(run.call_args.kwargs["capture_output"])
        with patch.object(wazuh, "run", side_effect=subprocess.CalledProcessError(
                127, ["docker"], stderr=disposable)):
            with self.assertRaises(wazuh.IndexerHashError) as error:
                wazuh.bcrypt(disposable)
            self.assertNotIn(disposable, str(error.exception))
        with patch.object(wazuh, "run", return_value=SimpleNamespace(stdout="not a hash")):
            with self.assertRaises(wazuh.IndexerHashError):
                wazuh.bcrypt(disposable)

    def test_resource_checks_fail_closed(self):
        valid = {"OSType": "linux", "Architecture": "x86_64", "NCPU": 4, "MemTotal": 8 * 1024**3}
        wazuh.preflight(valid, 50 * 1024**3)
        for bad in ({"NCPU": 3}, {"MemTotal": 7 * 1024**3}, {"OSType": "windows"}, {"Architecture": "386"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                wazuh.preflight(dict(valid, **bad), 50 * 1024**3)
        with self.assertRaises(ValueError):
            wazuh.preflight(valid, 49 * 1024**3)

    def test_compose_hardening_and_upstream_drift(self):
        creds = {name: "fake-" + name for name in ("admin", "dashboard", "api", "reader")}
        output = wazuh.hardened_compose(UPSTREAM_COMPOSE, creds)
        for forbidden in ("SecretPassword", "MyS3cr37P450r.*-", "DASHBOARD_PASSWORD=kibanaserver",
                          '"1515:1515"', '"55000:55000"', '"9200:9200"', "restart: always"):
            self.assertNotIn(forbidden, output)
        self.assertIn('"127.0.0.1:1514:1514"', output)
        self.assertIn('"127.0.0.1:8443:5601"', output)
        self.assertIn("networks: [default, aegis_link]", output)
        with self.assertRaises(ValueError):
            wazuh.hardened_compose(UPSTREAM_COMPOSE.replace("443:5601", "443:443"), creds)
        users = wazuh.users(creds, lambda value: "hash-" + value)
        self.assertEqual(set(users), {"_meta", "admin", "kibanaserver", "readall"})
        self.assertEqual(users["readall"]["backend_roles"], ["readall"])

    def test_connection_preserves_secrets_and_refuses_existing_integrations(self):
        original = "LIVE_DB=local-test\nLIVE_SESSION=local-session\nLIVE_WAZUH=false\nLIVE_INDEXER=\n"
        values = wazuh.connection_values({"reader": "disposable-reader"})
        result = wazuh.connected_env(original, values)
        self.assertIn("LIVE_DB=local-test\nLIVE_SESSION=local-session\n", result)
        self.assertIn("LIVE_INDEXER=https://wazuh.indexer:9200", result)
        self.assertEqual(wazuh.connected_env(result, values), result)
        for bad in (original.replace("false", "true"), original.replace("LIVE_INDEXER=", "LIVE_INDEXER=https://external.test"),
                    original + "LIVE_MANAGER_USER=existing\n", original + "LIVE_DB=duplicate\n"):
            with self.assertRaises(ValueError):
                wazuh.connected_env(bad, values)

    def test_prepare_is_atomic_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "private" / "stack"

            def fake_run(args, **kwargs):
                if args[:2] == ["git", "clone"]:
                    stack = Path(args[-1]) / "single-node"
                    stack.mkdir(parents=True)
                    (stack / "docker-compose.yml").write_text(UPSTREAM_COMPOSE)
                    for relative, content in (
                        ("config/wazuh_dashboard/wazuh.yml", "password: MyS3cr37P450r.*-"),
                        ("config/wazuh_indexer/internal_users.yml", "default"),
                        ("config/wazuh_cluster/wazuh_manager.conf",
                         "<auth>\n    <disabled>no</disabled>\n    <use_password>no</use_password>\n    <ciphers>HIGH:!ADH:!EXP:!MD5:!RC4:!3DES:!CAMELLIA:@STRENGTH</ciphers>\n  </auth>"),
                    ):
                        file = stack / relative
                        file.parent.mkdir(parents=True, exist_ok=True)
                        file.write_text(content)
                    return SimpleNamespace(stdout="")
                if args[:2] == ["git", "rev-parse"]:
                    return SimpleNamespace(stdout=revision)
                raise AssertionError("Unexpected subprocess")

            def fake_compose(folder, *args, **kwargs):
                if args[0] == "run":
                    for name in wazuh.CERT_FILES:
                        (folder / "config/wazuh_indexer_ssl_certs" / name).write_text("-----BEGIN CERTIFICATE-----")

            with patch.object(wazuh, "HOME", home), \
                    patch.object(wazuh, "check_resources"), \
                    patch.object(wazuh, "run", side_effect=fake_run), \
                    patch.object(wazuh, "compose", side_effect=fake_compose), \
                    patch.object(wazuh, "users", side_effect=lambda creds: {"fixture": True}):
                revision = "unexpected"
                with self.assertRaises(ValueError):
                    wazuh.prepare()
                self.assertFalse(home.exists())
                revision = wazuh.REVISION
                wazuh.prepare()
                self.assertEqual((home / "revision").read_text().strip(), revision)
                self.assertEqual((home / "credentials.json").stat().st_mode & 0o777, 0o600)
                self.assertEqual(home.stat().st_mode & 0o777, 0o700)
                self.assertNotIn("SecretPassword", (home / "docker-compose.yml").read_text())
                self.assertIn(":!kRSA:@STRENGTH", (home / "config/wazuh_cluster/wazuh_manager.conf").read_text())
                with self.assertRaises(ValueError):
                    wazuh.prepare()

    def test_certificate_generator_restores_host_access_and_rejects_incomplete_output(self):
        with tempfile.TemporaryDirectory() as temp:
            stack = Path(temp)
            (stack / "config").mkdir()
            with patch.object(wazuh, "compose") as compose:
                with self.assertRaisesRegex(wazuh.CertificateGenerationError, "incomplete"):
                    wazuh.generate_certificates(stack)
                args = compose.call_args.args
                self.assertIn("--user", args)
                self.assertIn("0:0", args)
                script = args[args.index("-ec") + 1]
                self.assertIn("yum install -y findutils", script)
                self.assertIn("trap", script)
                self.assertIn("chmod 0700 /certificates", script)
                self.assertIn("openssl verify", script)
                self.assertTrue(compose.call_args.kwargs["capture_output"])
                directory = stack / "config/wazuh_indexer_ssl_certs"
                for name in wazuh.CERT_FILES:
                    (directory / name).write_text("-----BEGIN CERTIFICATE-----")
                wazuh.generate_certificates(stack)
                compose.side_effect = subprocess.CalledProcessError(
                    1, ["docker"], stderr="private-test-value")
                with self.assertRaises(wazuh.CertificateGenerationError) as error:
                    wazuh.generate_certificates(stack)
                self.assertNotIn("private-test-value", str(error.exception))

    def test_ca_install_permissions_and_safe_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.pem"
            source.write_bytes(b"disposable CA")
            directory = wazuh.ensure_ca_directory(root)
            self.assertEqual(directory.stat().st_mode & 0o777, 0o755)
            with patch.object(Path, "open", side_effect=PermissionError("private-test")):
                # Mock just the source read so the forced open error is the destination.
                with patch.object(Path, "read_bytes", return_value=b"disposable CA"):
                    with self.assertRaisesRegex(wazuh.CertificateConnectionError, "Cannot write"):
                        wazuh.install_ca(root, source)
            wazuh.install_ca(root, source)
            ca = directory / "wazuh.pem"
            self.assertEqual(ca.stat().st_mode & 0o777, 0o644)
            wazuh.install_ca(root, source)
            source.write_bytes(b"different CA")
            with self.assertRaisesRegex(wazuh.CertificateConnectionError, "Refusing to replace"):
                wazuh.install_ca(root, source)
            self.assertEqual(ca.read_bytes(), b"disposable CA")
            ca.unlink()
            ca.symlink_to(source)
            with self.assertRaisesRegex(wazuh.CertificateConnectionError, "symlinked"):
                wazuh.install_ca(root, source)

    def test_certificate_repair_requires_both_stacks_stopped_and_matching_ca(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stack = root / "stack"
            directory = stack / "config/wazuh_indexer_ssl_certs"
            directory.mkdir(parents=True)
            (stack / "revision").write_text(wazuh.REVISION)
            (directory / "root-ca.pem").write_text("disposable")
            ca = wazuh.ensure_ca_directory(root) / "wazuh.pem"
            ca.write_text("different")
            with patch.object(wazuh, "ROOT", root), \
                    patch.object(wazuh, "validated_home", return_value=stack), \
                    patch.object(wazuh, "check_local_docker"), \
                    patch.object(wazuh, "run", return_value=SimpleNamespace(stdout="running")) as run:
                with self.assertRaisesRegex(wazuh.CertificateGenerationError, "Stop both"):
                    wazuh.repair_certificates()
                run.return_value = SimpleNamespace(stdout="")
                with self.assertRaisesRegex(wazuh.CertificateGenerationError, "differs"):
                    wazuh.repair_certificates()
                ca.write_text("disposable")
                wazuh.repair_certificates()
                args = run.call_args.args[0]
                self.assertIn("none", args)
                self.assertIn("install_strict_certs", args[args.index("-ec") + 1])

    def test_patch_cipher_migration_and_legacy_marker(self):
        old = "<auth><ciphers>HIGH:!ADH:!EXP:!MD5:!RC4:!3DES:!CAMELLIA:@STRENGTH</ciphers></auth>"
        new = wazuh.hardened_enrollment_ciphers(old)
        self.assertIn("!kRSA:@STRENGTH", new)
        self.assertEqual(wazuh.hardened_enrollment_ciphers(new), new)
        self.assertEqual(wazuh.hardened_enrollment_ciphers("<auth></auth>"), "<auth></auth>")
        with self.assertRaises(ValueError):
            wazuh.hardened_enrollment_ciphers("<auth><ciphers>HIGH</ciphers></auth>")
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            marker = home / "revision"
            marker.write_text(wazuh.LEGACY_REVISION)
            with patch.object(wazuh, "HOME", home):
                self.assertEqual(wazuh.validated_home(), home)
                self.assertEqual(wazuh.STACK_RELEASES[wazuh.stack_revision(home)], "4.14.9")
                marker.write_text("unknown")
                with self.assertRaises(ValueError):
                    wazuh.validated_home()

    def test_local_only_enrollment_config_and_migration(self):
        vendor = "<auth>\n    <disabled>no</disabled>\n    <use_password>no</use_password>\n  </auth>"
        old = vendor.replace("<disabled>no", "<disabled>yes").replace("<use_password>no", "<use_password>yes")
        desired = wazuh.local_enrollment_config(vendor)
        self.assertEqual(wazuh.local_enrollment_config(old), desired)
        self.assertIn("<remote_enrollment>no</remote_enrollment>", desired)
        self.assertIn("<disabled>no</disabled>", desired)
        self.assertEqual(wazuh.local_enrollment_config(desired), desired)
        with self.assertRaises(ValueError):
            wazuh.local_enrollment_config(desired.replace("remote_enrollment>no", "remote_enrollment>yes"))
        with tempfile.TemporaryDirectory() as tmp:
            stack = Path(tmp)
            config = stack / "config/wazuh_cluster/wazuh_manager.conf"
            config.parent.mkdir(parents=True)
            config.write_text(old)
            config.chmod(0o600)
            with patch.object(wazuh, "validated_home", return_value=stack), \
                    patch.object(wazuh, "check_local_docker"), \
                    patch.object(wazuh, "run", return_value=SimpleNamespace(stdout="running")) as run:
                with self.assertRaisesRegex(ValueError, "Stop"):
                    wazuh.enable_local_enrollment()
                self.assertEqual(config.read_text(), old)
                run.return_value = SimpleNamespace(stdout="")
                wazuh.enable_local_enrollment()
                self.assertEqual(config.read_text(), desired)
                self.assertEqual(config.stat().st_mode & 0o777, 0o600)
                with patch.object(wazuh, "compose", return_value=SimpleNamespace(stdout="wazuh-authd not running")) as compose:
                    with self.assertRaisesRegex(ValueError, "not running"):
                        wazuh.check_enrollment_daemon(stack)
                    compose.return_value = SimpleNamespace(stdout="wazuh-authd is running...")
                    with self.assertRaisesRegex(ValueError, "database"):
                        wazuh.check_enrollment_daemon(stack)
                    ready = "wazuh-authd is running...\nwazuh-db is running...\nwazuh-maild not running..."
                    compose.return_value = SimpleNamespace(stdout=ready)
                    wazuh.check_enrollment_daemon(stack)
                    compose.side_effect = subprocess.CalledProcessError(1, ["docker"], output=ready)
                    wazuh.check_enrollment_daemon(stack)
                    compose.side_effect = subprocess.CalledProcessError(1, ["docker"], output="")
                    with self.assertRaises(ValueError):
                        wazuh.check_enrollment_daemon(stack)

    def test_managed_sync_preserves_credentials_and_refuses_external(self):
        creds = {"reader": "test-only"}
        original = wazuh.connected_env("LIVE_DB=local\nLIVE_WAZUH=false\n", wazuh.connection_values(creds))
        enabled = wazuh.sync_env(original, creds)
        self.assertIn("LIVE_MONITORING=true", enabled)
        self.assertIn("LIVE_FINDINGS=true", enabled)
        self.assertIn("LIVE_DB=local", enabled)
        self.assertIn("LIVE_PASSWORD=test-only", enabled)
        self.assertEqual(wazuh.sync_env(enabled, creds), enabled)
        self.assertEqual(wazuh.connected_env(enabled, wazuh.connection_values(creds)), enabled)
        with self.assertRaises(ValueError):
            wazuh.sync_env("LIVE_WAZUH=false\n", creds)
        with self.assertRaises(ValueError):
            wazuh.sync_env(original + "LIVE_MANAGER=https://external.test\n", creds)
        with self.assertRaises(ValueError):
            wazuh.sync_env(original, {"reader": "different"})

    def test_connection_is_local_preserves_config_and_refuses_running_workspace(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stack = root / "stack"
            stack.mkdir(mode=0o700)
            (stack / "credentials.json").write_text('{"reader":"disposable-reader"}')
            ca = stack / "config/wazuh_indexer_ssl_certs/root-ca.pem"
            ca.parent.mkdir(parents=True)
            ca.write_text("disposable CA")
            env = root / ".env.aegis-live.local"
            original = "LIVE_DB=disposable-test\nLIVE_WAZUH=false\n"
            env.write_text(original)
            with patch.object(wazuh, "validated_home", return_value=stack), \
                    patch.object(wazuh, "ROOT", root), \
                    patch.object(wazuh, "check_local_docker"), \
                    patch.object(wazuh, "ensure_network"), \
                    patch.object(wazuh, "run", return_value=SimpleNamespace(stdout="running")) as run:
                with self.assertRaisesRegex(ValueError, "Stop Live"):
                    wazuh.connect()
                self.assertEqual(env.read_text(), original)
                run.return_value = SimpleNamespace(stdout="")
                wazuh.connect()
                self.assertIn("LIVE_DB=disposable-test", env.read_text())
                self.assertIn("LIVE_MANAGED_WAZUH=true", env.read_text())
                self.assertEqual(env.stat().st_mode & 0o777, 0o600)
                self.assertEqual((root / "deploy/local/certs/wazuh.pem").read_text(), "disposable CA")

    def test_remote_docker_is_rejected(self):
        with patch.dict("os.environ", {"DOCKER_HOST": "ssh://remote.test"}):
            with self.assertRaises(ValueError):
                wazuh.check_local_docker()

    def test_managed_launcher_uses_internal_network_and_overlay(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(start, "LIVE", Path(tmp) / "live"), \
                patch.object(start.sys, "argv", ["start.py", "check-wazuh", "--mode", "live"]), \
                patch.object(start.subprocess, "run", return_value=SimpleNamespace(stdout="")) as run:
            start.initialize(start.LIVE)
            original = start.LIVE.read_text()
            start.LIVE.write_text(wazuh.connected_env(original, wazuh.connection_values({"reader": "test-only"})))
            start.main()
            self.assertTrue(any(str(v).endswith("managed-wazuh.yaml") for v in run.call_args.args[0]))
            self.assertEqual(run.call_args.kwargs["env"]["LIVE_INTERNAL"], "true")

if __name__ == "__main__":
    unittest.main()
