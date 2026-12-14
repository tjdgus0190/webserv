"""모델 라벨 블라인드 처리 (명세 7.4, README 4.5).

- 실행마다 후보를 무작위 라벨 M1..Mn으로 바꾼다(secrets 기반, 재현 불가가 의도).
- 라벨↔모델 매핑(단가·출처 포함)은 실행 디렉터리 **밖**의 봉인 파일에 쓰고, 매니페스트에는 SHA-256만 남긴다.
- 암호화는 하지 않는다. 표준 라이브러리만으로 안전한 암호화를 만들 수 없어서다. 보관자는 OS 권한(0600)과
  별도 저장소로 통제하고, 필요하면 age/gpg 등 외부 도구로 암호화한다 [확인 필요: 보관 절차를 qa와 합의].
- 응답 ID(resp_xxxxxxxx)는 심판·사람 평가자용으로 라벨과 무관한 무작위 값이다.
"""
from __future__ import annotations

import json
import os
import secrets

from .util import sha256_bytes


def assign_labels(candidate_ids: list[str]) -> dict[str, str]:
    """후보 ID -> 라벨."""
    order = list(candidate_ids)
    for i in range(len(order) - 1, 0, -1):
        j = secrets.randbelow(i + 1)
        order[i], order[j] = order[j], order[i]
    return {cid: f"M{i + 1}" for i, cid in enumerate(order)}


def new_response_id() -> str:
    return "resp_" + secrets.token_hex(4)


def write_sealed_key(path: str, run_id: str, mapping: dict[str, dict]) -> str:
    """mapping: 라벨 -> 모델 설명(키 값 없음). 파일 SHA-256을 돌려준다."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    data = json.dumps({"run_id": run_id, "labels": mapping}, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return sha256_bytes(data)


def read_sealed_key(path: str, expected_sha256: str) -> dict:
    with open(path, "rb") as f:
        data = f.read()
    if sha256_bytes(data) != expected_sha256:
        raise ValueError("봉인 키 해시가 매니페스트와 다름: 다른 실행의 키이거나 변조됨")
    return json.loads(data)
