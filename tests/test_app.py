"""Unit tests. Run: python3 -m unittest discover -s tests -v

The SSL test serves a real (self-signed, 10-day) certificate from a local
TLS server and points the checker at it, so expiry parsing is verified
end-to-end without needing outbound internet.
"""
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ["DATABASE_PATH"] = str(Path(tempfile.mkdtemp()) / "test.db")

import checker  # noqa: E402
import check_due  # noqa: E402
import store  # noqa: E402


class NormalizeTests(unittest.TestCase):
    def test_strips_scheme_path_port(self):
        self.assertEqual(
            checker.normalize_domain("https://www.Example.com:443/path?x=1"),
            "www.example.com",
        )

    def test_rejects_junk(self):
        for bad in ["", "not a domain", "localhost", "127.0.0.1", "-bad-.com"]:
            with self.assertRaises(ValueError):
                checker.normalize_domain(bad)


class ThresholdTests(unittest.TestCase):
    def test_thresholds(self):
        self.assertIsNone(check_due.due_threshold(45))
        self.assertEqual(check_due.due_threshold(30), 30)
        self.assertEqual(check_due.due_threshold(20), 30)
        self.assertEqual(check_due.due_threshold(14), 14)
        self.assertEqual(check_due.due_threshold(7), 7)
        self.assertEqual(check_due.due_threshold(1), 1)
        self.assertEqual(check_due.due_threshold(-3), 1)


class StoreTests(unittest.TestCase):
    def test_free_plan_limit_one_domain(self):
        store.init_db()
        first = store.add_monitor("a@example.com", "example.com")
        self.assertTrue(first["ok"])
        again = store.add_monitor("a@example.com", "example.com")
        self.assertTrue(again["ok"] and again["already_monitoring"])
        second = store.add_monitor("a@example.com", "other.com")
        self.assertFalse(second["ok"])
        self.assertTrue(second["upgrade_required"])
        store.set_plan("a@example.com", "pro", license_key="TEST-KEY")
        self.assertTrue(store.add_monitor("a@example.com", "other.com")["ok"])


class LocalTlsCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cert, key = f"{cls.tmp}/cert.pem", f"{cls.tmp}/key.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-keyout", key, "-out", cert, "-days", "10",
             "-subj", "/CN=example.com/O=Test CA",
             "-addext", "subjectAltName=DNS:example.com,DNS:www.example.com"],
            check=True, capture_output=True,
        )
        cls.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.ctx.load_cert_chain(cert, key)
        cls.server = socket.socket()
        cls.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        cls.server.bind(("127.0.0.1", 0))
        cls.server.listen(5)
        cls.port = cls.server.getsockname()[1]
        cls.stop = threading.Event()
        cls.thread = threading.Thread(target=cls._serve, daemon=True)
        cls.thread.start()

    @classmethod
    def _serve(cls):
        cls.server.settimeout(0.5)
        while not cls.stop.is_set():
            try:
                conn, _ = cls.server.accept()
            except (socket.timeout, OSError):
                continue
            try:
                with cls.ctx.wrap_socket(conn, server_side=True):
                    pass
            except (ssl.SSLError, OSError):
                pass

    @classmethod
    def tearDownClass(cls):
        cls.stop.set()
        cls.server.close()

    def test_check_ssl_reads_real_certificate(self):
        original = checker._open_tcp
        checker._open_tcp = lambda host, timeout: socket.create_connection(
            ("127.0.0.1", self.port), timeout=timeout
        )
        try:
            result = checker.check_ssl("example.com")
        finally:
            checker._open_tcp = original
        self.assertEqual(result["issuer"], "Test CA")
        self.assertIn(result["days_remaining"], (9, 10))
        self.assertTrue(result["hostname_covered"])
        self.assertFalse(result["trusted"])  # self-signed
        self.assertEqual(result["status"], "invalid")
        self.assertTrue(result["tls_version"].startswith("TLS"))


if __name__ == "__main__":
    unittest.main()


class CronAndRateLimitTests(unittest.TestCase):
    def test_monitor_rate_limit_bucket(self):
        import app
        ip = "203.0.113.99"
        for _ in range(5):
            self.assertFalse(app.rate_limited(ip, limit=5, window=3600,
                                              bucket="monitor-test"))
        self.assertTrue(app.rate_limited(ip, limit=5, window=3600,
                                         bucket="monitor-test"))
        # checker bucket is independent
        self.assertFalse(app.rate_limited(ip, bucket="check-test"))

    def test_cron_endpoint_auth(self):
        import app as app_module
        os.environ["CRON_SECRET"] = "test-secret"
        server = app_module.ThreadingHTTPServer(("127.0.0.1", 0),
                                                app_module.Handler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            import urllib.request, urllib.error, json as _json
            def post(secret=None):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/cron/check",
                    data=b"{}", method="POST",
                    headers={"Content-Type": "application/json",
                             **({"X-Cron-Secret": secret} if secret else {})})
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        return r.status, _json.loads(r.read())
                except urllib.error.HTTPError as e:
                    return e.code, _json.loads(e.read())
            self.assertEqual(post()[0], 401)
            self.assertEqual(post("wrong")[0], 401)
            code, body = post("test-secret")
            self.assertEqual(code, 200)
            self.assertTrue(body["ok"])
            self.assertIn("checked", body)
        finally:
            server.shutdown()
