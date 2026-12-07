"""Repeat launches reuse Atlas without touching its data or unrelated servers."""
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPException
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from trading_agent import server


def fake_connection(payload=None, *, raw=None, status=200,
                    server_header="ForexWorkspace/0.1 Python/3.12"):
    response = MagicMock()
    response.status = status
    body = raw if raw is not None else json.dumps(payload).encode("utf-8")
    response.read.side_effect = lambda limit=-1: body if limit < 0 else body[:limit]
    response.getheader.side_effect = lambda key, default=None: server_header if key.lower() == "server" else default
    response.headers = {"Server": server_header}
    connection = MagicMock()
    connection.getresponse.return_value = response
    connection.__enter__.return_value = connection
    return connection


class ExistingWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="atlas-launch-test-")
        self.data_dir = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def health(self, directory=None):
        return {"ok": True, "application": "atlas-forex-workspace",
                "workspace_id": server.workspace_identity(directory or self.data_dir),
                "mode": "RESEARCH", "execution_enabled": False}

    def test_workspace_identity_is_stable_and_path_specific(self):
        self.assertEqual(server.workspace_identity(self.data_dir),
                         server.workspace_identity(self.data_dir / "."))
        self.assertNotEqual(server.workspace_identity(self.data_dir),
                            server.workspace_identity(self.data_dir / "other"))

    def test_verified_existing_workspace_is_reused(self):
        connection = fake_connection(self.health())
        with patch.object(server, "HTTPConnection", return_value=connection) as connect:
            result = server.existing_workspace_url(8848, self.data_dir)
        self.assertEqual(result, "http://127.0.0.1:8848")
        self.assertEqual(connect.call_args.args[:2], ("127.0.0.1", 8848))
        self.assertGreater(connect.call_args.kwargs["timeout"], 0)
        self.assertLessEqual(connect.call_args.kwargs["timeout"], 2)
        connection.request.assert_called_once_with("GET", "/api/health")

    def test_other_workspace_or_application_is_not_reused(self):
        for payload in (self.health(self.data_dir / "other"),
                        {**self.health(), "application": "unrelated-service"},
                        {**self.health(), "ok": False}):
            with self.subTest(payload=payload):
                with patch.object(server, "HTTPConnection", return_value=fake_connection(payload)):
                    self.assertIsNone(server.existing_workspace_url(8848, self.data_dir))

    def test_malformed_unhealthy_or_unreachable_endpoints_are_not_reused(self):
        for connection in (fake_connection(raw=b"<html>other app</html>"),
                           fake_connection(raw=b"[]"),
                           fake_connection(self.health(), status=503)):
            with self.subTest(connection=connection):
                with patch.object(server, "HTTPConnection", return_value=connection):
                    self.assertIsNone(server.existing_workspace_url(8848, self.data_dir))
        for failure in (ConnectionRefusedError("not running"), TimeoutError("timeout"), HTTPException("bad HTTP")):
            with self.subTest(failure=failure):
                connection=fake_connection(self.health())
                connection.request.side_effect=failure
                with patch.object(server, "HTTPConnection", return_value=connection):
                    self.assertIsNone(server.existing_workspace_url(8848, self.data_dir))

    def test_legacy_atlas_is_recognized_only_for_default_workspace(self):
        health = {"ok": True, "mode": "RESEARCH", "execution_enabled": False}
        state = {"app_name": "ATLAS · Forex Research Assistant", "mode": "RESEARCH", "execution_enabled": False}
        with patch.object(server, "HTTPConnection", side_effect=[fake_connection(health), fake_connection(state)]):
            self.assertEqual(server.existing_workspace_url(8848, server.PROJECT_ROOT / "data"),
                             "http://127.0.0.1:8848")
        with patch.object(server, "HTTPConnection", return_value=fake_connection(health)):
            self.assertIsNone(server.existing_workspace_url(8848, self.data_dir))

    def test_unrelated_legacy_server_is_not_opened(self):
        health = {"ok": True, "mode": "RESEARCH", "execution_enabled": False}
        state = {"app_name": "Unrelated app", "mode": "RESEARCH", "execution_enabled": False}
        with patch.object(server, "HTTPConnection", side_effect=[fake_connection(health), fake_connection(state)]):
            self.assertIsNone(server.existing_workspace_url(8848, server.PROJECT_ROOT / "data"))
        with patch.object(server, "HTTPConnection", return_value=fake_connection(health, server_header="OtherApp/1")):
            self.assertIsNone(server.existing_workspace_url(8848, server.PROJECT_ROOT / "data"))


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="atlas-main-test-")
        self.data_dir = Path(self.directory.name)
        self.arguments = ["run.py", "--port", "8848", "--data-dir", str(self.data_dir)]

    def tearDown(self):
        self.directory.cleanup()

    def test_repeat_launch_opens_existing_app_without_initializing_workspace(self):
        with patch.object(sys, "argv", self.arguments + ["--open"]), \
             patch.object(server, "existing_workspace_url", return_value="http://127.0.0.1:8848"), \
             patch.object(server, "Workspace") as workspace, \
             patch.object(server, "LocalHTTPServer") as listener, \
             patch.object(server, "load_environment"), \
             patch.object(server.logging, "basicConfig"), \
             patch.object(server.webbrowser, "open") as browser, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(server.main(), 0)
        workspace.assert_not_called()
        listener.assert_not_called()
        browser.assert_called_once_with("http://127.0.0.1:8848")

    def test_repeat_launch_without_open_flag_does_not_open_browser(self):
        with patch.object(sys, "argv", self.arguments), \
             patch.object(server, "existing_workspace_url", return_value="http://127.0.0.1:8848"), \
             patch.object(server, "Workspace") as workspace, \
             patch.object(server, "load_environment"), \
             patch.object(server.logging, "basicConfig"), \
             patch.object(server.webbrowser, "open") as browser, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(server.main(), 0)
        workspace.assert_not_called()
        browser.assert_not_called()

    def test_port_owned_by_other_service_remains_an_error(self):
        with patch.object(sys, "argv", self.arguments + ["--open"]), \
             patch.object(server, "existing_workspace_url", return_value=None), \
             patch.object(server, "Workspace"), \
             patch.object(server, "LocalHTTPServer", side_effect=OSError(10048, "address in use")), \
             patch.object(server, "load_environment"), \
             patch.object(server.logging, "basicConfig"), \
             patch.object(server.webbrowser, "open") as browser, \
             redirect_stderr(io.StringIO()):
            self.assertEqual(server.main(), 1)
        browser.assert_not_called()

    def test_concurrent_launch_race_reuses_the_winning_atlas_instance(self):
        with patch.object(sys, "argv", self.arguments + ["--open"]), \
             patch.object(server, "existing_workspace_url", side_effect=[None, "http://127.0.0.1:8848"]), \
             patch.object(server, "Workspace"), \
             patch.object(server, "LocalHTTPServer", side_effect=OSError(10048, "address in use")), \
             patch.object(server, "load_environment"), \
             patch.object(server.logging, "basicConfig"), \
             patch.object(server.webbrowser, "open") as browser, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(server.main(), 0)
        browser.assert_called_once_with("http://127.0.0.1:8848")


if __name__ == "__main__":
    unittest.main()
