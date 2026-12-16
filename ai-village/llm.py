"""LLM 연결: Ollama 클라이언트(스트리밍 포함)와, Ollama 없이 화면을 확인할 수 있는 목업."""
import asyncio
import json
import logging
import random
import re

import httpx

import config

log = logging.getLogger("llm")
THINK_RE = re.compile(r"<think>.*?</think>", re.S)


def _j(w, a, b):
    code = ord(w[-1]) - 0xAC00 if w else -1
    return a if 0 <= code < 11172 and code % 28 else b


def parse_json(text):
    text = THINK_RE.sub("", text or "").strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass
    return None


def _options(temperature, max_tokens):
    o = {"temperature": temperature, "num_ctx": config.NUM_CTX, "top_p": 0.9, "repeat_penalty": 1.12}
    if max_tokens:
        o["num_predict"] = max_tokens
    return o


class OllamaLLM:
    name = "ollama"

    def __init__(self):
        self.client = httpx.AsyncClient(base_url=config.OLLAMA_URL, timeout=300)
        self.embed_ok = True

    async def available(self):
        try:
            r = await self.client.get("/api/tags", timeout=3)
            r.raise_for_status()
            return [m["name"] for m in r.json().get("models", [])]
        except Exception:
            return None

    def _payload(self, model, messages, stream, temperature, max_tokens, json_mode=False):
        p = {"model": model, "messages": messages, "stream": stream, "think": False,
             "keep_alive": config.KEEP_ALIVE, "options": _options(temperature, max_tokens)}
        if json_mode:
            p["format"] = "json"
        return p

    async def warmup(self, model):
        """모델을 미리 GPU에 올려 첫 대답이 늦지 않게 한다."""
        try:
            await self.client.post("/api/chat", json=self._payload(model, [{"role": "user", "content": "안녕"}], False, 0.1, 1))
            log.info("모델 예열 완료: %s", model)
        except Exception as e:
            log.warning("모델 예열 실패: %s", e)

    async def chat(self, model, messages, json_mode=False, temperature=0.8, task=None, ctx=None, max_tokens=None):
        r = await self.client.post("/api/chat", json=self._payload(model, messages, False, temperature, max_tokens, json_mode))
        r.raise_for_status()
        return THINK_RE.sub("", r.json()["message"]["content"]).strip()

    async def chat_json(self, model, messages, temperature=0.8, task=None, ctx=None, max_tokens=None):
        for _ in range(2):
            out = await self.chat(model, messages, json_mode=True, temperature=temperature, max_tokens=max_tokens)
            data = parse_json(out)
            if isinstance(data, dict):
                return data
            log.warning("JSON 파싱 실패, 재시도: %s", out[:200])
        return None

    async def stream(self, model, messages, temperature=0.85, task=None, ctx=None, max_tokens=None):
        """글자가 만들어지는 대로 조금씩 돌려준다. <think> 블록은 걸러낸다."""
        buf, thinking, started = "", None, False
        async with self.client.stream("POST", "/api/chat", json=self._payload(model, messages, True, temperature, max_tokens)) as r:
            r.raise_for_status()
            async for line in r.aiter_lines():
                if not line:
                    continue
                obj = json.loads(line)
                piece = obj.get("message", {}).get("content", "")
                if piece:
                    if thinking is None:  # 처음 몇 글자로 <think> 여부 판단
                        buf += piece
                        s = buf.lstrip()
                        if s.startswith("<think>"):
                            thinking = True
                        elif len(s) >= 7 or not "<think>".startswith(s[:7]):
                            thinking = False
                            piece, buf = buf, ""
                        else:
                            continue
                    if thinking:
                        buf += piece
                        if "</think>" in buf:
                            thinking = False
                            piece, buf = buf.split("</think>", 1)[1], ""
                        else:
                            continue
                    if not started:
                        piece = piece.lstrip()
                        started = bool(piece)
                    if piece:
                        yield piece
                if obj.get("done"):
                    break
        if buf and not thinking:
            yield buf

    async def embed(self, text):
        if not self.embed_ok:
            return None
        try:
            r = await self.client.post("/api/embed", json={"model": config.EMBED_MODEL, "input": text,
                                                           "keep_alive": config.KEEP_ALIVE})
            r.raise_for_status()
            return r.json()["embeddings"][0]
        except Exception as e:
            log.warning("임베딩 사용 불가 (%s) → 글자 기반 기억 검색으로 전환", e)
            self.embed_ok = False
            return None


class MockLLM:
    """Ollama 없이 동작 확인용. 미리 정한 문장을 섞어 그럴듯한 결과를 만든다."""

    name = "mock"
    embed_ok = False

    TOPICS = ["요즘 날씨", "시장 물가", "도서관에 들어온 새 책", "어젯밤 선술집 소동",
              "공원에 핀 꽃", "마을 축제 준비", "새로 온 여행자", "빵집 신메뉴"]

    async def available(self):
        return []

    async def warmup(self, model):
        pass

    def _reply(self, task, ctx):
        heard = [m for m in ctx.get("memories", []) if "이야기" in m]
        if task == "act":
            return f"(목업) {ctx.get('name', '')}의 반응: {ctx.get('situation', '')[:50]}…"
        if task == "greet":
            g = random.choice(["어, 여행자님!\n오늘도 마을 구경 중이에요?", "안녕하세요.\n날씨 좋네요.", "어이, 거기!\n잠깐 얘기 좀 할래?"])
            if heard and random.random() < 0.6:
                g += "\n참, 들은 얘긴데… " + random.choice(heard)[:40]
            return f"(목업) {g}"
        if task == "nudge":
            return random.choice(["(목업) 음… 그러고 보니\n여행자님은 어디서 왔어요?", "..."])
        msg = ctx.get("message", "")
        if any(w in msg for w in ["바보", "싫어", "꺼져", "멍청"]):
            return "(목업) …그런 말은 좀 불쾌하네요."
        r = random.choice(["그래요? 재밌네요!\n더 얘기해 줘요.", "음, 그렇구나.\n저도 비슷한 생각 해 본 적 있어요.", "하하, 그런 얘기라면\n언제든지요!"])
        if heard and random.random() < 0.5:
            r += "\n참, 들은 얘긴데… " + random.choice(heard)[:40]
        return f"(목업) {r}"

    async def chat(self, model, messages, json_mode=False, temperature=0.8, task=None, ctx=None, max_tokens=None):
        return self._reply(task, ctx or {})

    async def stream(self, model, messages, temperature=0.85, task=None, ctx=None, max_tokens=None):
        text = self._reply(task, ctx or {})
        for i in range(0, len(text), 3):
            await asyncio.sleep(0.03)
            yield text[i:i + 3]

    async def chat_json(self, model, messages, temperature=0.8, task=None, ctx=None, max_tokens=None):
        ctx = ctx or {}
        if task == "conversation":
            a, b = ctx["a"], ctx["b"]
            topic = random.choice(self.TOPICS)
            data = {
                "summary": f"{a}{_j(a, '과', '와')} {b}{_j(b, '이', '가')} {topic}에 대해 이야기했다.",
                "summary_a": f"{b}{_j(b, '과', '와')} {topic} 이야기를 했다.",
                "summary_b": f"{a}{_j(a, '과', '와')} {topic} 이야기를 했다.",
                "affinity_a_to_b": random.randint(-2, 3), "affinity_b_to_a": random.randint(-2, 3),
                "importance": random.randint(2, 7),
            }
            if ctx.get("full"):
                data["dialogue"] = [{"speaker": a, "line": f"{b}, 혹시 {topic} 들었어?"},
                                    {"speaker": b, "line": "응, 조금. 너는 어떻게 생각해?"},
                                    {"speaker": a, "line": "글쎄, 좀 더 지켜봐야 할 것 같아."}]
            return data
        if task == "judge":
            msg = ctx.get("message", "")
            if any(w in msg for w in ["바보", "싫어", "꺼져", "멍청"]):
                return {"reaction": "짜증", "affinity_change": -8, "bond_change": 0}
            good = any(w in msg for w in ["고마", "좋아", "멋", "예쁘", "맛있"])
            return {"reaction": "기쁨" if good else "무덤덤", "affinity_change": 3 if good else 1, "bond_change": 1}
        if task == "summary":
            return {"memory": f"여행자와 이야기를 나눴다: {ctx.get('gist', '')[:60]}", "importance": 4}
        if task == "reflection":
            return {"insights": [f"요즘 {random.choice(self.TOPICS)} 이야기가 자주 들린다.", "여행자와 더 친해지고 싶다."]}
        return {}

    async def embed(self, text):
        return None
