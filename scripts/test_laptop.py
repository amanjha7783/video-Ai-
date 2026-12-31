import tempfile
import unittest
from pathlib import Path
from subprocess import CalledProcessError
from unittest.mock import patch

import laptop


class LaptopLauncherTests(unittest.TestCase):
    def test_new_environment_and_existing_config_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / ".env.example").write_text(
                laptop.PLACEHOLDER + "\nMAX_ACTIVE_JOBS_PER_USER=4\nLLM_THREADS=6\n", encoding="utf-8"
            )
            self.assertTrue(laptop.ensure_env(folder, 2))
            content = (folder / ".env").read_text(encoding="utf-8")
            self.assertRegex(content, r"SECRET_KEY=[a-f0-9]{64}")
            self.assertIn("MAX_ACTIVE_JOBS_PER_USER=1", content)
            self.assertIn("LLM_THREADS=2", content)
            self.assertFalse(laptop.ensure_env(folder, 4))
            self.assertEqual((folder / ".env").read_text(encoding="utf-8"), content)

    def test_host_is_exact_tailnet_machine(self):
        self.assertTrue(laptop.valid_tailnet_host("my-pc.tail123.ts.net"))
        for host in ("*.tail123.ts.net", "a.com", "https://x.y.ts.net", "x.y.ts.net:443", "x.y.ts.net/path", "x..ts.net", "x.y.ts.net.evil.com"):
            self.assertFalse(laptop.valid_tailnet_host(host), host)

    def test_audit_failure_blocks_remote_start(self):
        with patch.object(laptop, "installed_python", return_value=Path("python")), patch.object(
            Path, "is_file", return_value=True
        ), patch.object(laptop, "audit", side_effect=CalledProcessError(1, "audit")), patch.object(
            laptop, "run"
        ) as run:
            with self.assertRaises(CalledProcessError):
                laptop.start("my-pc.tail123.ts.net")
            run.assert_not_called()

    def test_private_start_never_inherits_tailnet_host(self):
        with patch.object(laptop, "installed_python", return_value=Path("python")), patch.object(
            Path, "is_file", return_value=True
        ), patch.dict(laptop.os.environ, {"VIDEOMIND_LAPTOP_TAILNET_HOST": "evil.example"}), patch.object(
            laptop, "run"
        ) as run, patch.object(laptop, "audit") as audit:
            laptop.start()
            self.assertEqual(run.call_args.kwargs["env"]["VIDEOMIND_LAPTOP_TAILNET_HOST"], "")
            self.assertIn("127.0.0.1", run.call_args.kwargs["env"]["CORS_ORIGINS"])
            audit.assert_not_called()

    def test_verify_rejects_remote_model(self):
        with patch.object(laptop, "read_json", side_effect=[
            {"status": "ok", "llm_provider": "remote"},
            {"status": "ready", "worker_mode": "embedded", "worker_online": True, "storage": "local"},
            {"status": "ready"},
        ]):
            with self.assertRaisesRegex(SystemExit, "Local AI model"):
                laptop.verify()


if __name__ == "__main__":
    unittest.main()
