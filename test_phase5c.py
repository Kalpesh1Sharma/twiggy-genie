"""Railway environment, local restart and external verifier contracts."""

import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx
from pydantic import ValidationError
from genie import storage
from genie.server import LocalServer
import verify_deployment as verify
import setup_catalogue
import preflight

HOST = "demo.up.railway.app"


def edge():
    # The Windows test server has a temporary disk instead of a Linux mount.
    with patch.object(storage, "writable"):
        import app
    assert app.settings.port == int(os.environ["PORT"])
    return app.app


class Hosting(unittest.TestCase):
    def test_railway_settings(self):
        from genie.config import Settings
        from dotenv import dotenv_values

        config = json.loads(Path("railway.json").read_bytes())
        self.assertEqual(config["build"]["dockerfilePath"], "Dockerfile")
        d = config["deploy"]
        self.assertEqual(
            (d["numReplicas"], d["requiredMountPath"], d["healthcheckPath"]),
            (1, "/state", "/health/ready"),
        )
        self.assertGreater(d["drainingSeconds"], 25)
        self.assertLessEqual(d["restartPolicyMaxRetries"], 3)
        env = dotenv_values(".env.railway.example")
        self.assertEqual(env.pop("DB"), "/state/twiggy.db")
        with patch.dict(
            os.environ,
            {
                **env,
                "DB": str(Path.cwd() / "test.db"),
                "PORT": "8781",
                "PUBLIC_HOST": HOST,
            },
            clear=True,
        ):
            cfg = Settings(_env_file=None)
            self.assertTrue(cfg.production and cfg.railway)
            self.assertFalse(cfg.cloud_enabled or cfg.debug or cfg.trusted_proxies)
            self.assertEqual(cfg.port, 8781)
            self.assertLessEqual(cfg.global_daily * cfg.reserve_usd, cfg.daily_usd)
            for invalid in [
                dict(PUBLIC_HOST=HOST + ",localhost"),
                dict(PUBLIC_HOST="healthcheck.railway.app"),
                dict(TRUSTED_PROXIES="127.0.0.1"),
                dict(GENIE_PRODUCTION="false"),
            ]:
                with (
                    self.subTest(invalid=invalid),
                    patch.dict(os.environ, invalid),
                    self.assertRaises(ValidationError),
                ):
                    Settings(_env_file=None)

    def test_mount_and_permissions(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            db = root / "twiggy.db"
            with (
                patch.multiple(storage, ROOT=root, DB=db),
                patch.dict(os.environ, DB=str(db), RAILWAY_VOLUME_MOUNT_PATH=str(root)),
            ):
                with (
                    patch.object(storage, "mounted", return_value=False),
                    self.assertRaises(RuntimeError),
                ):
                    storage.writable()
                with patch.object(storage, "mounted", return_value=True):
                    with (
                        patch.dict(os.environ, DB=str(root / "other.db")),
                        self.assertRaises(RuntimeError),
                    ):
                        storage.writable()
                    with (
                        patch.dict(os.environ, RAILWAY_VOLUME_MOUNT_PATH="/wrong"),
                        self.assertRaises(RuntimeError),
                    ):
                        storage.writable()
                    storage.writable()
                    self.assertFalse(db.exists())
                    db.touch()
                    with (
                        patch.object(os, "access", side_effect=[True, False]),
                        self.assertRaises(RuntimeError),
                    ):
                        storage.writable()
                    os.link(db, root / "alias")
                    with self.assertRaises(RuntimeError):
                        storage.check_mount()

    def test_production_host_origin_stream(self):
        with (
            patch.dict(
                os.environ,
                GENIE_RAILWAY="true",
                GENIE_PRODUCTION="true",
                GENIE_CLOUD_ENABLED="false",
                PUBLIC_HOST=HOST,
                TRUSTED_PROXIES="",
            ),
            LocalServer(factory="test_phase5c:edge") as server,
            httpx.Client(
                base_url=server.url,
                trust_env=False,
                headers={
                    "host": HOST,
                    "origin": "https://" + HOST,
                    "X-Forwarded-Proto": "http",
                    "X-Forwarded-Host": "wrong.invalid",
                    "X-Real-IP": "192.0.2.1",
                },
            ) as c,
        ):
            health = {"host": "healthcheck.railway.app"}
            self.assertEqual(
                c.get("/health/ready", headers=health).json(), {"ready": True}
            )
            for path in ["/", "/api/profile", "/mcp"]:
                self.assertEqual(c.get(path, headers=health).status_code, 400)
            for h in [HOST + ".invalid", HOST + ":9999"]:
                self.assertEqual(c.get("/", headers={"host": h}).status_code, 400)
            for origin in ["null", "https://wrong.invalid", "http://" + HOST]:
                self.assertEqual(
                    c.post(
                        "/api/eval/token",
                        headers={"origin": origin},
                        json=verify.profile(),
                    ).status_code,
                    403,
                )
            c.headers["authorization"] = (
                "Bearer "
                + c.post("/api/eval/token", json=verify.profile())
                .raise_for_status()
                .json()["token"]
            )
            self.assertEqual(
                c.post("/mcp", headers={"origin": "https://wrong.invalid"}).status_code,
                403,
            )
            with c.stream("POST", "/api/chat", json={"text": "Show me dinner"}) as r:
                self.assertEqual(r.headers["x-accel-buffering"], "no")
                self.assertTrue(json.loads(next(r.iter_lines()))["progress"])
            r = c.post("/api/chat", json={"text": "Show me dinner"})
            metrics = json.loads(r.text.splitlines()[-1])["metrics"]
            self.assertEqual(metrics["models"], [])
            self.assertEqual(metrics["provider"], "deterministic")
            self.assertFalse(c.post("/api/view_cart", json={}).json()["items"])

    def test_restart_and_backup(self):
        from genie.maintenance import backup

        with LocalServer() as s, httpx.Client(base_url=s.url, trust_env=False) as c:

            def call(op, **body):
                return c.post("/api/" + op, json=body).raise_for_status().json()

            c.headers["authorization"] = (
                "Bearer " + call("eval/token", **verify.profile())["token"]
            )
            call("add_to_cart", dish_id="D0001")
            approval = call("preview_order")["confirmation_id"]
            s.stop()
            s.start()
            self.assertEqual(c.get("/api/orders").json(), [])
            oid = call("place_order", confirmation_id=approval)["order"]["order_id"]
            restored = Path(s.tmp.name) / "snapshot.db"
            with closing(sqlite3.connect(s.path)) as conn:
                backup(conn, restored)
                with self.assertRaises(FileExistsError):
                    backup(conn, restored)
            for destination in [s.path, str(restored)]:
                s.stop()
                s.path = destination
                s.start()
                self.assertIn(
                    c.post(
                        "/api/place_order", json={"confirmation_id": approval}
                    ).status_code,
                    (400, 409, 422),
                )
                self.assertEqual(
                    [o["order_id"] for o in c.get("/api/orders").json()], [oid]
                )
                self.assertFalse(call("view_cart")["items"])


class Acceptance(unittest.TestCase):
    def test_target_and_redaction(self):
        with patch.dict(os.environ, TWIGGY_VERIFY_HOST=HOST):
            base = "https://" + HOST
            self.assertEqual(verify.target(base + "/"), base)
            for url in [
                base + "/path",
                "http://" + HOST,
                base + "?token=x",
                "https://sub." + HOST,
                "https://user@" + HOST,
                base + ".invalid",
            ]:
                with self.assertRaises(ValueError):
                    verify.target(url)
            opts = verify.parser().parse_args(
                ["--base-url", base, "--output", "unused.json"]
            )
            for error, status in [
                (httpx.ReadTimeout("sensitive"), "blocked"),
                (AssertionError("sensitive"), "failed"),
                (ImportError("sensitive"), "unverified"),
            ]:
                with patch.object(verify, "health", side_effect=error):
                    r = asyncio.run(verify.run(opts))
                    self.assertEqual(r["checks"]["health"]["status"], status)
                    self.assertNotIn("sensitive", json.dumps(r))

    def test_read_only_probe(self):
        with LocalServer() as s:
            opts = verify.parser().parse_args(
                ["--base-url", s.url, "--streaming", "--output", "unused.json"]
            )
            r = asyncio.run(verify.run(opts))
            self.assertEqual(r["checkout"], "skipped_authorization")
            result = r["checks"]["mcp"]
            self.assertEqual(result["status"], "passed")
            self.assertEqual(result["model_attempts"], 0)
            self.assertFalse(
                {"place_order", "add_to_cart", "cancel_order"}.intersection(
                    result["tool_names"]
                )
            )
            self.assertEqual(result["sessions_revoked"], 2)
            self.assertIsNone(preflight.SECRET.search(json.dumps(r)))

    def test_source_and_release_boundary(self):
        import release

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            setup_catalogue.install(Path("data"), root)
            self.assertTrue(setup_catalogue.check(root))
            (root / "dishes.csv").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                setup_catalogue.install(Path("data"), root)
            self.assertEqual((root / "dishes.csv").read_bytes(), b"changed")
        files = release.names()
        self.assertFalse(
            any(
                f.startswith("data/")
                or f.endswith((".db", ".log", ".zip"))
                or f == ".env"
                for f in files
            )
        )
        self.assertTrue(
            {"railway.json", ".env.railway.example", "genie/storage.py"} <= files
        )
        self.assertTrue(preflight.SECRET.search("Bearer " + "X" * 35))
        self.assertTrue(preflight.LOCAL.search("C" + ":/Users/demo"))
        self.assertIn(
            "two-minute-demo",
            preflight.anchors(Path("WALKTHROUGH.md").read_text(encoding="utf8")),
        )

    def test_loopback_schema_cache_validates_every_response(self):
        from types import SimpleNamespace
        from jsonschema import ValidationError as InvalidResult, SchemaError

        with patch.dict(os.environ, DB=":memory:", GENIE_PROVIDER="deterministic"):
            from agent import LoopbackSession, _output_validator
        from unittest.mock import AsyncMock

        session = LoopbackSession(AsyncMock(), AsyncMock())
        schema = {
            "type": "object",
            "required": ["n"],
            "properties": {"n": {"type": "integer"}},
        }
        session._tool_output_schemas["probe"] = schema

        async def check():
            value = SimpleNamespace(structuredContent={"n": 1})
            await session._validate_tool_result("probe", value)
            hits = _output_validator.cache_info().hits
            value.structuredContent = {"n": "bad"}
            with self.assertRaises(InvalidResult):
                await session._validate_tool_result("probe", value)
            self.assertEqual(_output_validator.cache_info().hits, hits + 1)
            schema["properties"]["n"]["type"] = "string"
            await session._validate_tool_result("probe", value)
            schema["type"] = "invalid"
            with self.assertRaises(SchemaError):
                await session._validate_tool_result("probe", value)
            value.structuredContent = None
            with self.assertRaises(RuntimeError):
                await session._validate_tool_result("probe", value)

        asyncio.run(check())

    def test_public_docker_build_uses_clean_context(self):
        from zipfile import ZipFile
        import docker_check

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "release.zip"
            with ZipFile(source, "w") as archive:
                archive.writestr("data/.gitkeep", b"")

            def inspect(*args):
                self.assertEqual(
                    args[:-1],
                    ("build", "--build-arg", "TWIGGY_DATASET_URL", "-t", "local"),
                )
                self.assertEqual(
                    [p.name for p in (Path(args[-1]) / "data").iterdir()], [".gitkeep"]
                )

            with (
                patch.object(docker_check, "docker", side_effect=inspect) as cli,
                patch.object(docker_check, "verify") as verify_mock,
            ):
                with (
                    patch.dict(os.environ, TWIGGY_DATASET_URL=""),
                    self.assertRaises(SystemExit),
                ):
                    docker_check.build("local", source)
                with patch.dict(
                    os.environ, TWIGGY_DATASET_URL="https://example.invalid/input.zip"
                ):
                    docker_check.build("local", source)
                    verify_mock.assert_called_once()
                    with ZipFile(source, "a") as archive:
                        archive.writestr("data/dishes.json", b"[]")
                    with self.assertRaises(SystemExit):
                        docker_check.build("local", source)
                cli.assert_called_once()
        dockerfile = Path("Dockerfile").read_text()
        self.assertLess(
            dockerfile.index("ARG TWIGGY_DATASET_URL"),
            dockerfile.index("--official-download"),
        )
        self.assertIn("!data/.gitkeep", Path(".dockerignore").read_text().splitlines())
