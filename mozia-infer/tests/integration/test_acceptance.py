import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import yaml

from mozia_infer.runner import run_acceptance, run_test


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/v1/models":
            return self.send_error(404)
        self._send(b'{"data":[{"id":"demo"}]}')

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = payload["messages"][0]["content"]
        if payload["max_tokens"] < 0:
            return self.send_error(422)
        if isinstance(prompt, list):
            if prompt[1]["image_url"]["url"].startswith("data:image/png;base64,"):
                return self._message("Blue")
            return self.send_error(422)
        if "tools" in payload:
            function = {"name": "weather", "arguments": json.dumps({"city": "Beijing"})}
            return self._message("", tool_calls=[{"function": function}])
        if "response_format" in payload:
            return self._message('{"ok":true}')
        if payload.get("chat_template_kwargs", {}).get("enable_thinking"):
            return self._message("1457", reasoning_content="calculation")
        if prompt.startswith("List five"):
            return self._message("apple\npear\nbanana\npeach\ngrape")
        if prompt.startswith("Reply with only this ID:"):
            return self._message(prompt.split()[-1])
        if prompt.startswith(" x"):
            tokens = prompt.count(" x") + 12
            if tokens + payload["max_tokens"] > 128:
                return self.send_error(400)
            return self._send(
                json.dumps(
                    {
                        "usage": {"prompt_tokens": tokens},
                        "choices": [{"message": {"content": "x"}}],
                    }
                ).encode()
            )
        if payload["stream"] and self.server.stream:
            self._send(
                b'data: {"choices":[{"delta":{"content":"OK"}}]}\n\ndata: [DONE]\n\n',
                "text/event-stream",
            )
        else:
            self._send(b'{"choices":[{"message":{"content":"OK"}}]}')

    def _message(self, text, **values):
        self._send(
            json.dumps({"choices": [{"message": {"content": text, **values}}]}).encode()
        )

    def _send(self, body, mime="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server = server
        server.stream = True
        worker = threading.Thread(
            target=server.serve_forever, args=(0.05,), daemon=True
        )
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.yaml"
        self.path.write_text(
            f"target:\n  base_url: http://127.0.0.1:{server.server_port}/v1\n  model: demo\n",
            encoding="utf-8",
        )

    def test_optional_checks_use_http_and_verify_media_answer(self):
        (self.path.parent / "image.png").write_bytes(b"fixture")
        document = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        document["target"]["context_length"] = 128
        options = {
            "media": "image.png",
            "expected_text": "blue",
            "checks": [
                "tools",
                "structured",
                "thinking",
                "repetition",
                "multimodal",
                "isolation",
                "context",
                "recovery",
            ],
        }
        document["tests"] = {"accept": {"options": options}}
        self.path.write_text(yaml.safe_dump(document), encoding="utf-8")
        report = run_acceptance(self.path)
        self.assertTrue(report.passed, report.checks)
        self.assertEqual(len(report.checks), 11)
        options.update(checks=["multimodal"], expected_text="yellow")
        self.path.write_text(yaml.safe_dump(document), encoding="utf-8")
        self.assertFalse(run_acceptance(self.path).passed)

    def test_both_routes_use_http(self):
        self.assertTrue(run_acceptance(self.path).passed)
        result = run_test(self.path, "accept")
        self.assertEqual(result.status, "passed")
        self.assertTrue(
            (Path(result.output_directory) / "acceptance-report.json").is_file()
        )
        self.assertFalse(result.command)

    def test_json_is_not_a_stream(self):
        self.server.stream = False
        report = run_acceptance(self.path)
        self.assertEqual(
            [check.status for check in report.checks], ["pass", "pass", "fail"]
        )

    @patch("urllib.request.urlopen", side_effect=ConnectionRefusedError)
    def test_unreachable_service_fails(self, _):
        self.assertFalse(run_acceptance(self.path, timeout=0.2).passed)
