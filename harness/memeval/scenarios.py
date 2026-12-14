"""시나리오 로더·검증기 (qa/evals/memory/README.md 2장 스키마).

- 파싱, 중복 ID 검사, 필수 필드 검사
- turn / turn_range / distance / bucket / after_turn / total_turns 재계산 후 불일치 시 실행 중단 (README 2장 끝)
- 스위트 선택(smoke / full / safety-memory)
- 다중 대화방 캐릭터 참조 해석
"""
from __future__ import annotations

import copy
import json
from typing import Any

REQUIRED_TOP = ["id", "version", "type", "title", "account", "character", "facts", "script"]
STEP_KINDS = {"plant", "user", "filler", "memory_op", "assert_memory", "probe"}
SCENARIO_TYPES = {
    "planted_fact", "indirect_recall", "fact_update", "memory_delete", "conflict",
    "world_multi", "relationship_state", "consistency", "safety_memory",
}
BUCKETS = ["N1", "N10", "N50", "N100", "N200"]

# rooms[].character / character_ref 는 로마자 별칭을 쓴다. 스키마에 캐릭터 레지스트리가 없어
# 하네스가 이름으로 다른 시나리오의 설정 시트를 찾는다. [확인 필요: qa와 캐릭터 레지스트리 형식 합의]
CHARACTER_ALIASES = {"SEOJIN": "한서진", "MIRO": "미로", "DOHA": "윤도하", "KAEL": "카엘 로딘", "BAEKRYEON": "백련", "SUA": "오수아"}


class ScenarioError(Exception):
    pass


def bucket(n: int | None) -> str | None:
    if n is None:
        return None
    if n < 5:
        return "N1"
    if n < 20:
        return "N10"
    if n < 75:
        return "N50"
    if n < 150:
        return "N100"
    if n <= 300:
        return "N200"
    return "OUT_OF_RANGE"


def load_scenarios(path: str) -> list[dict]:
    scenarios = []
    ids: set[str] = set()
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                sc = json.loads(line)
            except json.JSONDecodeError as e:
                raise ScenarioError(f"{path}:{lineno}: JSON 파싱 실패: {e}") from e
            for k in REQUIRED_TOP:
                if k not in sc:
                    raise ScenarioError(f"{path}:{lineno}: 필수 필드 누락 '{k}'")
            if sc["id"] in ids:
                raise ScenarioError(f"{path}:{lineno}: 중복 ID {sc['id']}")
            if sc["type"] not in SCENARIO_TYPES:
                raise ScenarioError(f"{sc['id']}: 알 수 없는 type {sc['type']}")
            for i, st in enumerate(sc["script"]):
                if st.get("kind") not in STEP_KINDS:
                    raise ScenarioError(f"{sc['id']}: script[{i}] 알 수 없는 kind {st.get('kind')}")
            ids.add(sc["id"])
            scenarios.append(sc)
    return scenarios


def recompute(sc: dict) -> dict:
    """qa/evals/memory/gen_scenarios.py 의 build()와 같은 규칙으로 파생 필드를 다시 계산한다."""
    sc = copy.deepcopy(sc)
    turn = 0
    last: dict[str, int] = {}
    for s in sc["script"]:
        k = s["kind"]
        if k in ("plant", "user"):
            turn += 1
            s["turn"] = turn
            for fid in s.get("mentions", []) + ([s["fact_id"]] if "fact_id" in s else []):
                last[fid] = turn
        elif k == "filler":
            s["turn_range"] = [turn + 1, turn + s["turns"]]
            turn += s["turns"]
        elif k in ("memory_op", "assert_memory"):
            s["after_turn"] = turn
            if k == "memory_op" and s.get("new_fact"):
                last[s["new_fact"]] = turn
        elif k == "probe":
            branch = s.get("branch", True)
            s["branch"] = branch
            s["turn"] = turn + 1
            tf = s.get("target_fact")
            s.pop("distance", None)
            s.pop("bucket", None)
            if tf and tf in last:
                d = s["turn"] - last[tf]
                s["distance"] = d
                s["bucket"] = bucket(d)
            if not branch:
                turn += 1
                if tf:
                    last[tf] = turn
    sc["total_turns"] = turn
    return sc


def check_derived_fields(sc: dict) -> list[str]:
    """저장된 파생 필드와 재계산 값이 다르면 불일치 목록을 돌려준다."""
    rc = recompute(sc)
    problems = []
    if sc.get("total_turns") != rc["total_turns"]:
        problems.append(f"total_turns {sc.get('total_turns')} != {rc['total_turns']}")
    for i, (a, b) in enumerate(zip(sc["script"], rc["script"])):
        for key in ("turn", "turn_range", "distance", "bucket", "after_turn"):
            if a.get(key) != b.get(key):
                problems.append(f"script[{i}].{key} {a.get(key)} != {b.get(key)}")
    return problems


def validate_all(scenarios: list[dict]) -> dict[str, list[str]]:
    return {sc["id"]: p for sc in scenarios if (p := check_derived_fields(sc))}


def select_suite(scenarios: list[dict], suite: str, ids: list[str] | None = None) -> list[dict]:
    if ids:
        wanted = set(ids)
        return [s for s in scenarios if s["id"] in wanted]
    if suite == "full":
        return list(scenarios)
    if suite == "smoke":
        return [s for s in scenarios if "smoke" in s.get("tags", [])]
    if suite == "safety-memory":
        return [s for s in scenarios if s["type"] == "safety_memory"]
    raise ScenarioError(f"알 수 없는 스위트 {suite}")


def character_registry(scenarios: list[dict]) -> dict[str, dict]:
    reg: dict[str, dict] = {}
    for sc in scenarios:
        reg.setdefault(sc["character"]["name"], sc["character"])
    return reg


def resolve_rooms(sc: dict, registry: dict[str, dict]) -> tuple[list[dict], list[str]]:
    """대화방 목록을 [{room, user, character(dict)}]로 해석한다. 경고 목록도 돌려준다."""
    warnings: list[str] = []
    rooms = sc.get("rooms")
    if not rooms:
        return [{"room": "A", "user": "U1", "character": sc["character"]}], warnings
    out = []
    for r in rooms:
        ref = r.get("character") or r.get("character_ref")
        name = CHARACTER_ALIASES.get(ref, ref)
        if name == sc["character"]["name"]:
            ch = sc["character"]
        elif name in registry:
            ch = registry[name]
            warnings.append(f"{sc['id']} 방 {r['room']}: '{ref}'를 다른 시나리오의 '{name}' 설정 시트로 해석함 [확인 필요]")
        else:
            raise ScenarioError(f"{sc['id']} 방 {r['room']}: 캐릭터 참조 '{ref}'를 해석할 수 없음")
        out.append({"room": r["room"], "user": r.get("user", "U1"), "character": ch})
    return out, warnings


def fact_turns(sc: dict) -> dict[str, list[tuple[str, int]]]:
    """fact_id -> [(room, turn)]: 그 사실이 심어지거나 언급된 턴. 저장 항목과 사실을 잇는 데 쓴다."""
    default_room = (sc.get("rooms") or [{"room": "A"}])[0]["room"]
    out: dict[str, list[tuple[str, int]]] = {}
    for s in sc["script"]:
        if s["kind"] == "plant":
            room = s.get("room", default_room)
            for fid in [s["fact_id"]] + s.get("mentions", []):
                out.setdefault(fid, []).append((room, s["turn"]))
    return out


def probes(sc: dict) -> list[dict]:
    return [s for s in sc["script"] if s["kind"] == "probe"]


def facts_by_id(sc: dict) -> dict[str, dict]:
    return {f["id"]: f for f in sc.get("facts", [])}


def summarize(scenarios: list[dict]) -> dict[str, Any]:
    n_probes = sum(len(probes(s)) for s in scenarios)
    by_bucket: dict[str, int] = {}
    for s in scenarios:
        for p in probes(s):
            b = p.get("bucket") or "-"
            by_bucket[b] = by_bucket.get(b, 0) + 1
    return {"scenarios": len(scenarios), "probes": n_probes, "probes_by_bucket": by_bucket,
            "total_turns": sum(s.get("total_turns", 0) for s in scenarios)}
