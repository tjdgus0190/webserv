import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

import _helpers  # noqa: F401
from memeval.providers import ChatRequest, Price, ProviderConfigError, ProviderError, Usage, build_provider

MSGS = [
    {"role": "system", "content": "[시스템 규칙]\n- 규칙\n\n[설정 시트]\n- 이름: 가\n- 말투 등급: hao"},
    {"role": "system", "content": "[기억 노트]\n- 저 요즘 고양이 키워요. 이름은 모카고요."},
    {"role": "user", "content": "오늘 날씨 좋네요."},
    {"role": "assistant", "content": "그렇소."},
    {"role": "user", "content": "제가 키우는 고양이 이름 기억나요?"},
]


class MockProviderTests(unittest.TestCase):
    def test_deterministic_and_reads_memory(self):
        p = build_provider({"id": "m", "type": "mock", "profile": "context_reader"})
        a = p.generate(ChatRequest(MSGS, seed=1))
        b = build_provider({"id": "m", "type": "mock", "profile": "context_reader"}).generate(ChatRequest(MSGS, seed=1))
        self.assertEqual(a.text, b.text)
        self.assertIn("모카", a.text)
        self.assertTrue(a.text.rstrip().endswith("소."))  # 하오체 등급 반영
        self.assertTrue(a.latency_simulated)
        self.assertGreater(a.usage.in_tokens, 0)

    def test_window_only_ignores_memory_layers(self):
        p = build_provider({"id": "w", "type": "mock", "profile": "window_only"})
        self.assertNotIn("모카", p.generate(ChatRequest(MSGS, seed=1)).text)

    def test_prompt_cache_simulation(self):
        p = build_provider({"id": "m", "type": "mock"})
        first = p.generate(ChatRequest(MSGS, seed=1)).usage.cached_in_tokens
        second = p.generate(ChatRequest(MSGS, seed=2)).usage.cached_in_tokens
        self.assertEqual(first, 0)
        self.assertGreater(second, 0)

    def test_error_injection(self):
        p = build_provider({"id": "e", "type": "mock", "error_rate": 1.0})
        with self.assertRaises(ProviderError):
            p.generate(ChatRequest(MSGS))


class PriceTests(unittest.TestCase):
    def test_krw_and_usd_conversion(self):
        pk = Price.from_config({"in_per_1k_krw": 1.0, "cached_in_per_1k_krw": 0.1, "out_per_1k_krw": 4.0})
        self.assertAlmostEqual(pk.cost_krw(Usage(2000, 1000, 500)), (1000 * 1.0 + 1000 * 0.1 + 500 * 4.0) / 1000)
        pu = Price.from_config({"in_per_1m_usd": 1.0, "out_per_1m_usd": 2.0, "fx_krw_per_usd": 1000})
        self.assertAlmostEqual(pu.in_per_1k_krw, 1.0)
        with self.assertRaises(ProviderConfigError):
            Price.from_config({"in_per_1m_usd": 1.0})


class _FakeOpenAI(BaseHTTPRequestHandler):
    last_auth = None
    mode = "ok"

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeOpenAI.last_auth = self.headers.get("Authorization")
        _FakeOpenAI.last_body = body
        if _FakeOpenAI.mode == "500":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b'{"error":"boom"}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece in ["안녕", "하세요"]:
            self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]})}\n\n".encode())
        self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {}, 'finish_reason': 'stop'}]})}\n\n".encode())
        usage = {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 5,
                                          "prompt_tokens_details": {"cached_tokens": 100}}}
        self.wfile.write(f"data: {json.dumps(usage)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *a):
        pass


class OpenAICompatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 로컬 가짜 서버로 가는 요청이 환경의 프록시를 타지 않게 한다.
        cls._env = mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1,localhost", "NO_PROXY": "127.0.0.1,localhost"})
        cls._env.start()
        cls.srv = HTTPServer(("127.0.0.1", 0), _FakeOpenAI)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/v1"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls._env.stop()

    def cfg(self):
        return {"id": "oa", "type": "openai_compatible", "model": "fake-model", "base_url": self.url,
                "api_key_env": "MEMEVAL_TEST_KEY", "price": {"in_per_1k_krw": 1, "out_per_1k_krw": 1}}

    def test_missing_key_is_config_error(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MEMEVAL_TEST_KEY", None)
            with self.assertRaises(ProviderConfigError):
                build_provider(self.cfg())

    def test_streaming_usage_and_auth_from_env(self):
        _FakeOpenAI.mode = "ok"
        with mock.patch.dict(os.environ, {"MEMEVAL_TEST_KEY": "test-not-a-real-key"}):
            p = build_provider(self.cfg())
            r = p.generate(ChatRequest([{"role": "user", "content": "hi"}], seed=7))
        self.assertEqual(r.text, "안녕하세요")
        self.assertEqual((r.usage.in_tokens, r.usage.cached_in_tokens, r.usage.out_tokens), (120, 100, 5))
        self.assertEqual(_FakeOpenAI.last_auth, "Bearer test-not-a-real-key")
        self.assertEqual(_FakeOpenAI.last_body["seed"], 7)
        self.assertIsNotNone(r.ttft_ms)
        self.assertNotIn("test-not-a-real-key", json.dumps(p.describe()))

    def test_http_error_raises_provider_error(self):
        _FakeOpenAI.mode = "500"
        with mock.patch.dict(os.environ, {"MEMEVAL_TEST_KEY": "k"}):
            p = build_provider(self.cfg())
            with self.assertRaises(ProviderError):
                p.generate(ChatRequest([{"role": "user", "content": "hi"}]))

    def test_anthropic_stub_not_implemented(self):
        with mock.patch.dict(os.environ, {"MEMEVAL_TEST_KEY": "k"}):
            p = build_provider({"id": "c", "type": "anthropic_stub", "api_key_env": "MEMEVAL_TEST_KEY"})
            with self.assertRaises(NotImplementedError):
                p.generate(ChatRequest([{"role": "user", "content": "hi"}]))


if __name__ == "__main__":
    unittest.main()
