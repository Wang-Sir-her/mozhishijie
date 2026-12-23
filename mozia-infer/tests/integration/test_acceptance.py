import json
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import yaml

from mozia_infer.registry import OPTIONAL_CHECKS, Check
from mozia_infer.reports.acceptance import prepare, render
from mozia_infer.reports.collect import load_info, sglang_info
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
        if "chat_template_kwargs" in payload:
            flags = payload["chat_template_kwargs"]
            self.server.flags.append(flags)
            if self.server.reject_unknown and self.server.parameter not in flags:
                return self.send_error(422)
            if flags.get(self.server.parameter) or self.server.always_on:
                return self._message(
                    self.server.answer, reasoning_content="calculation"
                )
            return self._message("1457")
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
            json.dumps(
                {
                    "choices": [
                        {
                            "finish_reason": self.server.finish_reason,
                            "message": {"content": text, **values},
                        }
                    ]
                }
            ).encode()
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
        server.parameter = "enable_thinking"
        server.always_on = False
        server.answer = "1457"
        server.reject_unknown = False
        server.flags = []
        server.finish_reason = "stop"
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

    def thinking_check(self, parameter="auto"):
        doc = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        doc["tests"] = {
            "accept": {
                "options": {"checks": ["thinking"], "thinking_parameter": parameter}
            }
        }
        self.path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        return run_acceptance(self.path).checks[-1]

    def test_auto_thinking_handles_ignored_and_rejected_flags(self):
        self.server.parameter = "thinking"
        for rejected in (False, True):
            self.server.reject_unknown = rejected
            self.server.flags.clear()
            result = self.thinking_check()
            self.assertEqual(result.status, "pass", result.message)
            self.assertEqual(result.to_dict()["thinking_parameter"], "thinking")
            self.assertEqual(
                self.server.flags,
                [{"enable_thinking": True}, {"thinking": True}, {"thinking": False}],
            )

    def test_explicit_thinking_never_tries_another_parameter(self):
        self.assertEqual(self.thinking_check("thinking").status, "fail")
        self.assertEqual(self.server.flags, [{"thinking": True}])

    def test_thinking_requires_both_states_and_complete_answer(self):
        self.server.always_on = True
        self.assertEqual(self.thinking_check().status, "fail")
        self.server.always_on = False
        self.server.finish_reason = "length"
        self.assertIn("truncated", self.thinking_check().message)
        self.server.finish_reason = "stop"
        self.server.answer = "<think>1457</think>42"
        self.assertIn("invalid final answer", self.thinking_check().message)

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

    def test_registered_check_uses_shared_client_and_custom_option(self):
        def echo(client, options, cwd):
            answer = client.chat(options["question"])
            return {"message": answer["content"]}

        data = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        data["tests"] = {
            "accept": {"options": {"checks": ["echo"], "question": "Say OK"}}
        }
        self.path.write_text(yaml.safe_dump(data), encoding="utf-8")
        with patch.dict(OPTIONAL_CHECKS, {"echo": Check(echo, options=("question",))}):
            report = run_acceptance(self.path)
        self.assertTrue(report.passed)
        self.assertEqual(report.checks[-1].message, "OK")
        self.assertEqual(report.checks[-1].name, "echo")

    def test_report_exports_only_observed_fields(self):
        info = self.path.parent / "deployment.json"
        info.write_text(
            json.dumps(
                {
                    "startup": "serve --api-key hide-me",
                    "environment": {"OMP_NUM_THREADS": "8", "API_KEY": "hide-me"},
                }
            )
        )
        report = run_acceptance(self.path, report_info=load_info(info))
        page = Path(report.html_path)
        data = json.loads(page.with_suffix(".json").read_bytes())
        self.assertEqual(page.read_text(encoding="utf-8"), render(data))
        self.assertNotIn("hide-me", json.dumps(data))
        self.assertEqual(data["info"]["environment"], {"OMP_NUM_THREADS": "8"})
        self.assertEqual(
            data["results"]["openai-stream"]["actual"],
            {"chunks": 1, "assembled": True, "done": True},
        )
        self.assertEqual(data["results"]["chat"]["actual"]["finish_reason"], "missing")
        self.assertEqual(data["results"]["chat"]["status"], "fail")
        self.assertNotIn("openai-usage", data["results"])
        self.assertEqual(prepare(data)["total"]["counts"]["not_run"], 40)

    @patch("mozia_infer.reports.collect.urllib.request.urlopen")
    def test_node_metadata_whitelist_large_response(self, request):
        body = {
            "model_path": "x" * (2**20),
            "api_key": "secret",
            "version": "0.5.21",
            "tp_size": 8,
            "context_length": 524288,
        }
        request.return_value.__enter__.return_value.read.return_value = json.dumps(
            body
        ).encode()
        info = sglang_info("http://localhost:30000")
        self.assertEqual(
            info,
            {"engine": "SGLang 0.5.21", "parallel": "服务节点 TP=8", "context": 524288},
        )

    def test_both_routes_use_http(self):
        self.assertTrue(run_acceptance(self.path).passed)
        result = run_test(self.path, "accept")
        self.assertEqual(result.status, "passed")
        self.assertTrue(
            (Path(result.output_directory) / "acceptance-report.json").is_file()
        )
        self.assertFalse(result.command)
        root = Path(result.output_directory).parent
        with zipfile.ZipFile(root.with_suffix(".zip")) as archive:
            data = json.loads(archive.read("accept/acceptance.json"))
            self.assertEqual(
                render(data).encode(), archive.read("accept/acceptance.html")
            )

    def test_json_is_not_a_stream(self):
        self.server.stream = False
        report = run_acceptance(self.path)
        data = json.loads(Path(report.html_path).with_suffix(".json").read_bytes())
        self.assertEqual(data["results"]["openai-stream"]["status"], "fail")
        self.assertEqual(
            [check.status for check in report.checks], ["pass", "pass", "fail"]
        )

    @patch("urllib.request.urlopen", side_effect=ConnectionRefusedError)
    def test_unreachable_service_fails(self, _):
        self.assertFalse(run_acceptance(self.path, timeout=0.2).passed)
