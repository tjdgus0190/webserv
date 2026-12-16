"""기억 검색: 최근성 + 중요도 + 관련도 점수로 상위 기억을 꺼낸다 (Generative Agents 방식)."""
import math
import re


def _bigrams(s):
    s = re.sub(r"\s+", "", s or "")
    return {s[i:i + 2] for i in range(len(s) - 1)}


def text_sim(a, b):
    """임베딩이 없을 때 쓰는 글자 2-gram 유사도. 한국어 이름·단어 매칭에 꽤 잘 맞는다."""
    A, B = _bigrams(a), _bigrams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / math.sqrt(len(A) * len(B))


def cosine(u, v):
    if not u or not v or len(u) != len(v):
        return 0.0
    dot = sum(x * y for x, y in zip(u, v))
    nu = math.sqrt(sum(x * x for x in u))
    nv = math.sqrt(sum(y * y for y in v))
    return dot / (nu * nv) if nu and nv else 0.0


def retrieve(memories, query, now_tick, query_emb=None, k=6, exclude_ids=()):
    scored = []
    for m in memories:
        if m["id"] in exclude_ids:
            continue
        recency = 0.97 ** max(0, now_tick - m["tick"])
        importance = m.get("importance", 3) / 10
        if query_emb and m.get("embedding"):
            relevance = max(0.0, cosine(query_emb, m["embedding"]))
        else:
            relevance = text_sim(query, m["text"])
        scored.append((recency + importance + 1.5 * relevance, m))
    scored.sort(key=lambda x: -x[0])
    return [m for _, m in scored[:k]]


def recent_important(memories, now_tick, k=2):
    """최근이면서 중요한 기억: 다른 캐릭터에게 '소문'으로 전해지는 재료."""
    scored = [((0.9 ** max(0, now_tick - m["tick"])) * m.get("importance", 3), m)
              for m in memories if m.get("kind") != "reflection"]
    scored.sort(key=lambda x: -x[0])
    return [m for _, m in scored[:k]]
