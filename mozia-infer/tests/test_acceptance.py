import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from mozia_infer.acceptance import run_acceptance


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/v1/models": self._send({"data": [{"id": "demo"}]})
        else: self._send({})

    def do_POST(self):
        self._send({"choices": [{"message": {"content": "OK"}}]})

    def _send(self, data):
        body = json.dumps(data).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def log_message(self, *_): pass


class AcceptanceTests(unittest.TestCase):
    def test_acceptance_passes(self):
        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "config.yaml"
                path.write_text(f"target:\n  base_url: http://127.0.0.1:{server.server_port}\n  model: demo\noutput:\n  directory: {tmp}/results/{{timestamp}}\n", encoding="utf-8")
                report = run_acceptance(path)
                self.assertTrue(report.passed)
        finally: server.shutdown()

    def test_unreachable_service_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(f"target:\n  base_url: http://127.0.0.1:1\noutput:\n  directory: {tmp}/results/{{timestamp}}\n", encoding="utf-8")
            report = run_acceptance(path, timeout=0.2)
            self.assertFalse(report.passed)

