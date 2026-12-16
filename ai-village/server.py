"""실행: python server.py  → 브라우저에서 http://localhost:8000"""
import asyncio
import logging
import os
from contextlib import asynccontextmanager

from typing import Optional

import uvicorn
from fastapi import FastAPI, HTTPException
import json

from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import config
from llm import MockLLM, OllamaLLM
from world import World

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
log = logging.getLogger("server")
world: World = None


async def pick_llm():
    if config.LLM_MODE == "mock":
        return MockLLM()
    o = OllamaLLM()
    models = await o.available()
    if models is None:
        if config.LLM_MODE == "ollama":
            raise SystemExit(f"Ollama({config.OLLAMA_URL})에 연결할 수 없어요. Ollama를 먼저 실행해 주세요.")
        log.warning("Ollama에 연결할 수 없어 목업 모드로 실행해요 (화면 확인용).")
        return MockLLM()

    def has(m):
        return any(x == m or x == m + ":latest" or x.split(":")[0] == m for x in models)
    for m in {config.WORLD_MODEL, config.CHAT_MODEL}:
        if not has(m):
            log.warning("모델 '%s'이 없어요. 터미널에서 'ollama pull %s' 를 실행해 주세요.", m, m)
    if not has(config.EMBED_MODEL):
        log.warning("임베딩 모델 '%s'이 없어 글자 기반 기억 검색을 써요. (ollama pull %s 권장)",
                    config.EMBED_MODEL, config.EMBED_MODEL)
        o.embed_ok = False
    log.info("Ollama 연결됨 · 세계 모델: %s · 대화 모델: %s", config.WORLD_MODEL, config.CHAT_MODEL)
    return o


async def sim_loop():
    while True:
        await asyncio.sleep(config.TICK_SECONDS)
        if world.paused or world.lock.locked() or world.user_busy():
            continue
        try:
            await world.tick()
        except Exception:
            log.exception("틱 실패")


@asynccontextmanager
async def lifespan(app):
    global world
    world = World(await pick_llm())
    asyncio.create_task(world.llm.warmup(config.CHAT_MODEL))
    task = asyncio.create_task(sim_loop())
    print(f"\n  ▶ 브라우저에서 http://localhost:{config.PORT} 을 열어 주세요\n")
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan)
STATIC = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def bad(e):
    return HTTPException(status_code=400, detail=str(e))


class MoveReq(BaseModel):
    location: str


class ChatReq(BaseModel):
    char_id: str
    mode: str = "chat"          # chat | greet | nudge
    messages: list[str] = []


class CharIdReq(BaseModel):
    char_id: str


class StorageReq(BaseModel):
    item: str
    to_storage: bool = True


class GreetReq(BaseModel):
    char_id: str


class ActionReq(BaseModel):
    char_id: str
    action: str
    item: Optional[str] = None
    quest_id: Optional[str] = None
    child_name: Optional[str] = None
    child_gender: Optional[str] = None


class BuyReq(BaseModel):
    char_id: str
    item: str


class QuestReq(BaseModel):
    quest_id: str


class CharReq(BaseModel):
    name: str
    persona: str
    gender: str = ""
    traits: dict = {}
    speech: str = ""
    goal: str = ""
    job: str = ""
    talk_style: str = ""
    likes_topics: str = ""
    dislikes_topics: str = ""
    liked_gifts: list[str] = []
    disliked_gifts: list[str] = []
    romance_open: bool = True
    model: str = ""
    favorites: list[str] = []
    color: str = ""
    image: Optional[str] = None  # None: 그대로, "": 기본 아바타, data URL: 새 일러스트


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/api/state")
def state():
    return world.public_state()


@app.get("/api/characters/{cid}")
def character(cid: str):
    try:
        return world.character_detail(cid)
    except ValueError as e:
        raise bad(e)


@app.post("/api/move")
def move(req: MoveReq):
    try:
        world.move_user(req.location)
    except ValueError as e:
        raise bad(e)
    return world.public_state()


@app.post("/api/chat/stream")
async def chat_stream(req: ChatReq):
    """주민의 대답을 만들어지는 대로 한 줄씩(JSON) 보낸다."""
    try:
        world.get_char(req.char_id)
    except ValueError as e:
        raise bad(e)

    async def gen():
        try:
            async for ev in world.chat_stream(req.char_id, req.mode, req.messages):
                yield (json.dumps(ev, ensure_ascii=False) + "\n").encode()
        except ValueError as e:
            yield (json.dumps({"t": "error", "msg": str(e)}, ensure_ascii=False) + "\n").encode()
        except Exception as e:
            log.exception("대화 실패")
            yield (json.dumps({"t": "error", "msg": f"모델 호출 실패: {e}"}, ensure_ascii=False) + "\n").encode()
    return StreamingResponse(gen(), media_type="application/x-ndjson", headers={"Cache-Control": "no-cache"})


@app.post("/api/chat/open")
async def chat_open(req: CharIdReq):
    try:
        world.chat_open(req.char_id)
    except ValueError as e:
        raise bad(e)
    return {"ok": True}


@app.post("/api/chat/close")
async def chat_close(req: CharIdReq):
    try:
        world.chat_close(req.char_id)
    except ValueError as e:
        raise bad(e)
    return {"ok": True}


@app.get("/api/home")
def home():
    return world.home_info()


@app.post("/api/home/storage")
def storage(req: StorageReq):
    try:
        world.storage_move(req.item, req.to_storage)
    except ValueError as e:
        raise bad(e)
    return world.home_info()


@app.post("/api/home/rest")
async def rest():
    await world.rest()
    return world.public_state()


@app.get("/api/characters/{cid}/actions")
def actions(cid: str):
    try:
        return world.available_actions(cid)
    except ValueError as e:
        raise bad(e)


@app.post("/api/action")
async def action(req: ActionReq):
    try:
        return await world.do_action(req.char_id, req.action, item=req.item, quest_id=req.quest_id,
                                     child_name=req.child_name, child_gender=req.child_gender)
    except ValueError as e:
        raise bad(e)
    except Exception as e:
        log.exception("행동 실패")
        raise HTTPException(status_code=502, detail=f"모델 호출 실패: {e}")


@app.post("/api/buy")
def buy(req: BuyReq):
    try:
        world.buy(req.char_id, req.item)
    except ValueError as e:
        raise bad(e)
    return world.public_state()


@app.post("/api/sleep")
async def sleep():
    if world.lock.locked():
        raise HTTPException(status_code=409, detail="주민들이 움직이는 중이에요. 잠시 후 다시 시도해 주세요")
    async with world.lock:
        try:
            world.sleep()
        except ValueError as e:
            raise bad(e)
    return world.public_state()


@app.post("/api/quest/collected")
def quest_collected(req: QuestReq):
    try:
        world.quest_collected(req.quest_id)
    except ValueError as e:
        raise bad(e)
    return world.public_state()


@app.get("/api/models")
def models():
    d = os.path.join(STATIC, "models")
    return sorted(f for f in os.listdir(d) if f.lower().endswith((".glb", ".gltf"))) if os.path.isdir(d) else []


@app.put("/api/characters/{cid}")
def update(cid: str, req: CharReq):
    try:
        world.update_character(cid, req.model_dump())
    except ValueError as e:
        raise bad(e)
    return {"ok": True}


@app.get("/api/characters/{cid}/image")
def image(cid: str):
    try:
        data, mime = world.image_bytes(cid)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return Response(data, media_type=mime, headers={"Cache-Control": "max-age=86400"})


@app.post("/api/characters")
async def create(req: CharReq):
    try:
        cid = await world.create_character(req.model_dump())
    except ValueError as e:
        raise bad(e)
    return {"id": cid}


@app.post("/api/tick")
async def manual_tick():
    if world.lock.locked():
        raise HTTPException(status_code=409, detail="이미 시간이 흐르는 중이에요")
    await world.tick()
    return world.public_state()


@app.post("/api/pause")
def pause():
    world.paused = not world.paused
    return {"paused": world.paused}


@app.post("/api/reset")
def reset():
    world.reset()
    return world.public_state()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=config.PORT, log_level="warning")
