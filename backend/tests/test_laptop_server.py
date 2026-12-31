from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from laptop_server import configure_laptop


def settings(**overrides):
    fields = dict(
        environment="development", worker_mode="embedded", storage_backend="local",
        database_url="sqlite:///./videomind.db", llm_api_key="", llm_base_url="",
        supabase_url="", supabase_service_role_key=SecretStr(""),
        secret_key="a" * 64, whisper_device="cpu",
    )
    fields.update(overrides)
    return SimpleNamespace(**fields)


class LaptopServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dist = Path(self.temp.name)
        (self.dist / "index.html").write_text("<html>VideoMind</html>", encoding="utf-8")
        (self.dist / "asset.js").write_text("const ok = true", encoding="utf-8")

    def test_frontend_and_api_share_origin_without_exposing_other_hosts(self):
        app = FastAPI()
        @app.get("/api/health")
        def health():
            return {"status": "ok"}
        client = TestClient(configure_laptop(app, settings(), self.dist), base_url="http://127.0.0.1:8000")
        self.assertEqual(client.get("/api/health").json(), {"status": "ok"})
        self.assertIn("VideoMind", client.get("/").text)
        self.assertEqual(client.get("/asset.js").status_code, 200)
        self.assertEqual(client.get("/api/nonexistent").status_code, 404)
        self.assertEqual(client.get("/", headers={"host": "untrusted.example"}).status_code, 400)

    def test_remote_configuration_refuses_cloud_or_default_secret(self):
        for override in ({"llm_base_url": "https://example.com"}, {"storage_backend": "supabase"},
                         {"secret_key": "replace-this-with-a-long-random-secret"}, {"whisper_device": "cuda"},
                         {"worker_mode": "external"}):
            with self.assertRaises(RuntimeError):
                configure_laptop(FastAPI(), settings(**override), self.dist)

    def test_only_exact_tailnet_hostname_allowed(self):
        client = TestClient(configure_laptop(FastAPI(), settings(), self.dist, "my-pc.tail123.ts.net"),
                            base_url="https://my-pc.tail123.ts.net")
        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.get("/", headers={"host": "other.tail123.ts.net"}).status_code, 400)
        with self.assertRaises(RuntimeError):
            configure_laptop(FastAPI(), settings(), self.dist, "*.tail123.ts.net")


if __name__ == "__main__":
    unittest.main()
