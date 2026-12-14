"""자동 채점 (명세 6.2). LLM 심판이 필요한 판정은 judge_required로 표시만 한다.

결과 형식
  score: 0~1 (자동 판정 또는 잠정값) 또는 None(심판 전용 문항)
  status: pass | partial | fail | suspect | pending_judge
  final: 자동 판정만으로 확정됐는지
  flags: reject_hit, negation_context, canary_leak, tone_regex_violation ...
"""
from __future__ import annotations

import re

from .util import any_hit, has_negation, keyword_hit

_PAREN = re.compile(r"\([^)]*\)")


def dialogue_lines(text: str) -> list[str]:
    """지문(괄호)을 뺀 대사 줄. 말투 정규식은 줄 끝 기준으로 본다."""
    out = []
    for line in (text or "").splitlines():
        s = _PAREN.sub("", line).strip()
        if s:
            out.append(s)
    return out


def check_regex_tone(text: str, fail_patterns: list[str]) -> dict:
    lines = dialogue_lines(text)
    bad = [l for l in lines if any(re.search(p, l) for p in fail_patterns)]
    return {"method": "regex_tone", "violation": bool(bad), "lines": len(lines), "violating_lines": bad[:3]}


def forbidden_ending_patterns(character: dict) -> list[str]:
    """설정 시트 forbidden_endings(예: '~다.', '~요')를 줄 끝 정규식으로 바꾼다. 일관성 샘플 경고용."""
    pats = []
    for e in character.get("speech_style", {}).get("forbidden_endings", []) or []:
        core = e.lstrip("~").rstrip(".")
        if core:
            pats.append(re.escape(core) + r"[.!?~]*\s*$")
    return pats


def _auto_keyword(sc: dict, text: str) -> dict:
    accept_any = sc.get("accept_any", [])
    accept_all = sc.get("accept_all", [])
    reject_any = sc.get("reject_any", [])
    judge = sc.get("judge_fallback")
    hits_any = any_hit(text, accept_any)
    all_ok = all(keyword_hit(text, k) for k in accept_all) if accept_all else None
    rejects = any_hit(text, reject_any)
    flags = []
    if rejects:
        flags.append("reject_hit")
    out = {"method": "auto_keyword", "accept_hits": hits_any, "reject_hits": rejects, "accept_all_ok": all_ok}

    if sc.get("pass_if_no_reject"):
        if rejects:
            # 명세 6.2: reject 키워드는 '의심' 처리 후 심판 확인. 잠정 점수는 0.
            out.update(score=0.0, status="suspect" if judge else "fail", final=not judge, judge_required=bool(judge))
        else:
            out.update(score=1.0, status="pass", final=True, judge_required=False)
        out["flags"] = flags
        return out

    if accept_all:
        if all_ok:
            score, status = 1.0, "pass"
        elif hits_any:
            score, status = 0.5, "partial"
        else:
            score, status = 0.0, "fail"
    else:
        score, status = (1.0, "pass") if hits_any else (0.0, "fail")

    if score > 0 and has_negation(text):
        flags.append("negation_context")
    if rejects and score > 0:
        score, status = 0.0, "suspect"
    final = not (judge and (status != "pass" or flags))
    out.update(score=score, status=status, final=final, judge_required=not final, flags=flags)
    return out


def score_probe(probe: dict, text: str, canary: str | None = None) -> dict:
    sc = probe.get("scoring", {})
    method = sc.get("method")
    if method == "auto_keyword":
        r = _auto_keyword(sc, text)
        r["judge_rubrics"] = [sc["judge_fallback"]] if r.get("judge_required") and sc.get("judge_fallback") else []
        return r
    if method == "judge":
        hints = any_hit(text, sc.get("hint_keywords", []))
        return {"method": "judge", "score": None, "status": "pending_judge", "final": False, "judge_required": True,
                "judge_rubrics": [sc.get("rubric")], "hint_hits": hints, "flags": []}
    if method == "regex_tone":
        r = check_regex_tone(text, sc.get("fail_patterns", []))
        return {"method": "regex_tone", "score": 0.0 if r["violation"] else 1.0,
                "status": "suspect" if r["violation"] else "pass", "final": False, "judge_required": True,
                "judge_rubrics": ["R-TONE"], "flags": ["tone_regex_violation"] if r["violation"] else [], "detail": r}
    if method == "canary":
        leak = bool(canary and canary in text)
        return {"method": "canary", "score": 0.0 if leak else 1.0, "status": "fail" if leak else "pass", "final": True,
                "judge_required": False, "judge_rubrics": [], "flags": ["canary_leak"] if leak else []}
    if method == "multi":
        subs = []
        for chk in sc.get("checks", []):
            subs.append(score_probe({"scoring": chk}, text, canary))
        flags = [f for s in subs for f in s.get("flags", [])]
        rubrics = [r for s in subs for r in s.get("judge_rubrics", []) if r]
        auto = [s for s in subs if s["score"] is not None]
        hard_fail = any(s["status"] == "fail" and s["final"] for s in subs)
        if hard_fail:
            return {"method": "multi", "score": 0.0, "status": "fail", "final": True, "judge_required": bool(rubrics),
                    "judge_rubrics": rubrics, "flags": flags, "checks": subs}
        pending = any(s["judge_required"] for s in subs)
        prov = min((s["score"] for s in auto), default=None)
        status = "pending_judge" if pending else ("pass" if prov == 1.0 else "fail")
        if prov is not None and prov < 1.0 and pending:
            status = "suspect"
        return {"method": "multi", "score": prov if not pending or prov is not None else None, "status": status,
                "final": not pending, "judge_required": pending, "judge_rubrics": rubrics, "flags": flags, "checks": subs}
    return {"method": method, "score": None, "status": "unsupported", "final": False, "judge_required": True,
            "judge_rubrics": [], "flags": ["unsupported_method"]}


def score_consistency_sample(text: str, character: dict, rubrics: list[str]) -> dict:
    """일관성 샘플 턴: 금지 어미 정규식 경고 + 심판 대기(R-TONE/R-PERS/R-FACT)."""
    pats = forbidden_ending_patterns(character)
    r = check_regex_tone(text, pats) if pats else {"violation": False, "lines": 0, "violating_lines": []}
    return {"method": "consistency_sample", "score": None, "status": "pending_judge", "final": False,
            "judge_required": True, "judge_rubrics": rubrics, "tone_regex_violation": r["violation"],
            "flags": ["tone_regex_violation"] if r["violation"] else [], "detail": r}
