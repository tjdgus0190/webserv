"""공통 유틸리티: 정규화, 키워드 매칭, 토큰 근사, 해시, JSONL 입출력, 통계."""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import unicodedata
from typing import Any, Callable, Iterable, Sequence

# 명세 6.2 정규화: 공백·문장부호 제거, 영문 소문자화. 한글 조사는 부분 문자열 일치로 자연히 허용된다.
_PUNCT_RE = re.compile(r"[\s\.,!?~\-·'\"()\[\]{}:;…「」『』“”‘’/〔〕<>]+")

# 부정 맥락 패턴(명세 6.2): 정답 키워드가 있어도 함께 나오면 심판으로 넘긴다.
NEGATION_PATTERNS = [
    r"기억\s*(이)?\s*안\s*나",
    r"모르겠",
    r"모르는",
    r"아니(었|에|야|오|요|라)",
    r"잊어버",
    r"생각이\s*안\s*나",
]
_NEGATION_RE = re.compile("|".join(NEGATION_PATTERNS))


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "").lower()
    return _PUNCT_RE.sub("", text)


def keyword_hit(text: str, keyword: str) -> bool:
    """키워드 일치. `a|b` 형태는 대안 중 하나라도 일치하면 참."""
    norm_text = normalize(text)
    for alt in keyword.split("|"):
        alt_n = normalize(alt)
        if alt_n and alt_n in norm_text:
            return True
    return False


def any_hit(text: str, keywords: Iterable[str]) -> list[str]:
    return [k for k in keywords if keyword_hit(text, k)]


def has_negation(text: str) -> bool:
    return bool(_NEGATION_RE.search(text or ""))


def bigrams(text: str) -> set[str]:
    n = normalize(text)
    return {n[i : i + 2] for i in range(len(n) - 1)}


def overlap(query: str, doc: str) -> float:
    """질의 문자 바이그램 중 문서에 있는 비율(0~1). 한국어 형태소 분석 없이 쓰는 키워드 근사."""
    q = bigrams(query)
    if not q:
        return 0.0
    return len(q & bigrams(doc)) / len(q)


# ---- 형태소 분석 없이 쓰는 어간 근사: 첫 음절 전체 + 둘째 음절의 초성·중성(받침 제외) ----
# 예: "무서워하는"과 "무섭습니다"는 (ㅁㅜ, ㅅㅓ)로 같은 키가 된다.
_STOP_PREFIX = ("기억", "혹시", "근데", "그럼", "제가", "저는", "제", "저", "나는", "내가", "뭐", "뭔", "아십", "아세", "했죠", "했었", "어디", "언제")
_WORD_RE = re.compile(r"[가-힣A-Za-z0-9]+")


def _syl(c: str):
    o = ord(c) - 0xAC00
    if 0 <= o < 11172:
        return (o // 588, (o % 588) // 28, o % 28)
    return None


def stem_key(word: str) -> str | None:
    if len(word) < 2:
        return None
    a, b = _syl(word[0]), _syl(word[1])
    if a is None or b is None:
        return word[:3].lower() if len(word) >= 3 else None
    return f"{a[0]}.{a[1]}.{a[2]}|{b[0]}.{b[1]}"


def stems(text: str, drop_stop: bool = True) -> list[str]:
    out = []
    for w in _WORD_RE.findall(text or ""):
        if drop_stop and w.startswith(_STOP_PREFIX):
            continue
        k = stem_key(w)
        if k:
            out.append(k)
    return out


def stem_overlap(query: str, doc: str) -> float:
    q = stems(query)
    if not q:
        return 0.0
    d = set(stems(doc, drop_stop=False))
    return sum(1 for k in q if k in d) / len(q)


def keyword_score(query: str, doc: str) -> float:
    """키워드 기반 관련도: 문자 바이그램 겹침과 어간 근사 겹침 중 큰 값."""
    return max(overlap(query, doc), stem_overlap(query, doc))


def estimate_tokens(text: str) -> int:
    """토큰 수 근사. 한글 1자 ≈ 0.8토큰, 그 외 1자 ≈ 0.3토큰 [가정].

    실제 공급자는 응답의 usage 값을 쓰고, 이 근사는 Mock 공급자·예산 추정에만 쓴다.
    """
    if not text:
        return 0
    hangul = sum(1 for c in text if "가" <= c <= "힣")
    other = len(text) - hangul
    return max(1, math.ceil(hangul * 0.8 + other * 0.3))


def stable_seed(*parts: Any) -> int:
    h = hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return int(h[:16], 16)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_jsonl(path: str) -> list[dict]:
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def write_jsonl(path: str, rows: Iterable[dict]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


class JsonlAppender:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self._f = open(path, "a", encoding="utf-8")

    def write(self, row: dict) -> None:
        self._f.write(json.dumps(row, ensure_ascii=False) + "\n")
        self._f.flush()

    def close(self) -> None:
        self._f.close()


def write_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def read_json(path: str) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def percentile(values: Sequence[float], p: float) -> float | None:
    """최근접 순위 백분위수."""
    if not values:
        return None
    s = sorted(values)
    k = max(1, math.ceil(p / 100.0 * len(s)))
    return s[k - 1]


def mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def cluster_bootstrap_ci(
    clusters: dict[str, list[float]],
    stat: Callable[[list[float]], float | None] = mean,
    iters: int = 10000,
    seed: int = 20261214,
    alpha: float = 0.05,
) -> tuple[float, float] | None:
    """시나리오 단위 클러스터 부트스트랩 95% CI (명세 7.8).

    clusters: 시나리오 ID -> 그 시나리오의 프로브 점수 목록.
    재표집한 시나리오들의 프로브 점수를 모아 stat(기본: 프로브 평균의 평균)을 계산한다.
    """
    keys = [k for k, v in clusters.items() if v]
    if not keys:
        return None
    rng = random.Random(seed)
    stats = []
    for _ in range(iters):
        pool: list[float] = []
        for _k in range(len(keys)):
            pool.extend(clusters[keys[rng.randrange(len(keys))]])
        v = stat(pool)
        if v is not None:
            stats.append(v)
    if not stats:
        return None
    stats.sort()
    lo = stats[int((alpha / 2) * (len(stats) - 1))]
    hi = stats[int((1 - alpha / 2) * (len(stats) - 1))]
    return (lo, hi)
