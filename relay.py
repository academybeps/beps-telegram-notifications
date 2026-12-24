"""Authenticated webhook queue to a fixed Telegram user account and group."""
import asyncio
import hmac
import json
import os
import sqlite3
import time
from contextlib import asynccontextmanager, closing
from typing import Literal
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, field_validator

EXPECTED_USER = "academyreads_bot"
GROUP_TITLE = "Продажи с Кристиной"
DB = os.getenv("QUEUE_DB", "queue.sqlite")


class Event(BaseModel):
    source: Literal["getcourse", "prodamus_xl"]
    kind: Literal["message", "order", "payment"]
    event_id: str = Field(min_length=1, max_length=160)
    text: str = Field(default="", max_length=3000)
    customer: str = Field(default="", max_length=250)
    course: str = Field(default="", max_length=250)
    amount: str = Field(default="", max_length=80)
    link: str = Field(default="", max_length=1000)

    @field_validator("link")
    @classmethod
    def safe_link(cls, value):
        if value and (urlparse(value).scheme != "https" or not urlparse(value).hostname):
            raise ValueError("link must be an HTTPS URL")
        return value


def connect():
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    with closing(connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS events (
          source TEXT NOT NULL, kind TEXT NOT NULL, event_id TEXT NOT NULL,
          payload TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
          next_at REAL NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(source, kind, event_id))""")


def enqueue(event):
    with closing(connect()) as db, db:
        cur = db.execute("INSERT OR IGNORE INTO events(source,kind,event_id,payload) VALUES(?,?,?,?)",
                         (event.source, event.kind, event.event_id, event.model_dump_json()))
        return cur.rowcount == 1


def next_event():
    with closing(connect()) as db:
        return db.execute("SELECT * FROM events WHERE sent=0 AND next_at<=? ORDER BY rowid LIMIT 1",
                          (time.time(),)).fetchone()


def update(row, success):
    with closing(connect()) as db, db:
        if success:
            # Remove message content after successful delivery.
            db.execute("UPDATE events SET sent=1,payload='' WHERE source=? AND kind=? AND event_id=?",
                       (row["source"], row["kind"], row["event_id"]))
        else:
            delay = min(3600, 5 * 2 ** min(row["attempts"], 10))
            db.execute("UPDATE events SET attempts=attempts+1,next_at=? WHERE source=? AND kind=? AND event_id=?",
                       (time.time() + delay, row["source"], row["kind"], row["event_id"]))


def render(event):
    source = "GetCourse" if event.source == "getcourse" else "Prodamus.XL"
    kind = {"message": "Новое сообщение", "order": "Новый заказ", "payment": "Успешная оплата"}[event.kind]
    parts = [f"{kind} · {source}"]
    for value in (event.customer, event.course, event.amount, event.text, event.link):
        if value:
            parts.append(value)
    return "\n".join(parts)[:4000]


def telegram_call(method, params=None):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    request = Request("https://api.telegram.org/bot" + token + "/" + method,
                      data=json.dumps(params or {}).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=20) as response:
            result = json.load(response)
    except Exception:
        # urllib exceptions may contain the token-bearing URL.
        raise RuntimeError("Telegram API request failed") from None
    if not result.get("ok"):
        raise RuntimeError("Telegram API returned an error")
    return result["result"]


async def worker(target):
    while True:
        row = next_event()
        if row is None:
            await asyncio.sleep(2)
            continue
        try:
            event = Event.model_validate_json(row["payload"])
            await asyncio.to_thread(telegram_call, "sendMessage", {
                "chat_id": target, "text": render(event), "link_preview_options": {"is_disabled": True}})
        except Exception as exc:
            print("Delivery failed:", type(exc).__name__, flush=True)
            update(row, False)
        else:
            update(row, True)


@asynccontextmanager
async def lifespan(app):
    if not os.getenv("WEBHOOK_SECRET") or len(os.environ["WEBHOOK_SECRET"]) < 32:
        raise RuntimeError("Set a random WEBHOOK_SECRET of at least 32 characters")
    me = await asyncio.to_thread(telegram_call, "getMe")
    if me.get("username", "").lower() != EXPECTED_USER or not me.get("is_bot"):
        raise RuntimeError("Token does not belong to @academyreads_bot")
    target = int(os.environ["TG_CHAT_ID"])
    chat = await asyncio.to_thread(telegram_call, "getChat", {"chat_id": target})
    if chat.get("title") != GROUP_TITLE or chat.get("type") not in ("group", "supergroup"):
        raise RuntimeError("Chat ID does not match the requested group")
    member = await asyncio.to_thread(telegram_call, "getChatMember",
                                     {"chat_id": target, "user_id": me["id"]})
    if member.get("status") not in ("member", "administrator", "creator"):
        raise RuntimeError("Bot is not a member of the requested group")
    init_db()
    task = asyncio.create_task(worker(target))
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.post("/events", status_code=202)
async def receive(event: Event, x_webhook_secret: str = Header(default="")):
    secret = os.environ.get("WEBHOOK_SECRET", "")
    if not secret or not hmac.compare_digest(x_webhook_secret, secret):
        raise HTTPException(401, "Unauthorized")
    return {"queued": enqueue(event)}


@app.get("/health")
async def health():
    return {"status": "ok"}
