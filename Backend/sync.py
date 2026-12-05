"""Product Finder Pro v3 - backend (FastAPI + Telethon).

How it works
  * TEXT search  : asks Telegram itself (same engine as the search box in the Telegram app),
                   so every post in every channel is found, always fresh.
  * PHOTO search : a small "shape fingerprint" of every product photo is kept in Supabase
                   (built from the tiny preview Telegram puts inside each photo message, so no
                   photo download is needed). Same product in other colours is found, other
                   products are not.
  * Pictures     : sent as a tiny blurred preview straight away, the sharp 320px picture is
                   fetched on demand while you scroll.

Security
  * every endpoint (except /health) needs a valid Supabase login; user id comes from the token
  * Telegram sessions are encrypted (Fernet) before they are saved
  * Telegram is used read-only: nothing is ever sent, forwarded or deleted
  * the browser never talks to the database; only this server does (service key)
"""
import asyncio
import base64
import binascii
import logging
import os
import re
import time
import uuid
from collections import OrderedDict, defaultdict, deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import httpx
import uvicorn
from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from supabase import Client, create_client
from telethon import TelegramClient, errors, events, types, utils
from telethon.sessions import StringSession

import ranking
import vision
from parsing import parse_message

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("pfp")
for noisy in ("telethon", "httpx", "httpcore", "hpack"):
    logging.getLogger(noisy).setLevel(logging.WARNING)


# --------------------------------------------------------------------------- config
def _env(*names: str, default: str = "") -> str:
    for n in names:
        v = os.getenv(n)
        if v and v.strip():
            return v.strip()
    return default


API_ID = int(_env("TELEGRAM_API_ID", default="0") or 0)
API_HASH = _env("TELEGRAM_API_HASH")
SUPABASE_URL = _env("SUPABASE_URL").rstrip("/")
SUPABASE_KEY = _env("SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_KEY")
ENC_KEY = _env("SESSION_ENC_KEY")
ALLOWED_ORIGINS = [
    o.strip().rstrip("/")
    for o in _env("ALLOWED_ORIGINS", default="https://product-finder-pro.vercel.app").split(",")
    if o.strip()
]
# any *.vercel.app site (and localhost) may call us; every call still needs a valid login token
ORIGIN_REGEX = _env("ALLOWED_ORIGIN_REGEX", default=r"https://[A-Za-z0-9-]+\.vercel\.app|http://localhost:\d+")
SEARCH_DAYS = int(_env("SEARCH_DAYS", default="90"))
INDEX_DAYS = int(_env("INDEX_DAYS", default="90"))
INDEX_MAX_PER_CHANNEL = int(_env("INDEX_MAX_PER_CHANNEL", default="1500"))
INDEX_CONCURRENCY = int(_env("INDEX_CONCURRENCY", default="6"))
QUICK_DAYS = int(_env("QUICK_DAYS", default="7"))        # first pass: only this many recent days, for every channel
QUICK_CAP = int(_env("QUICK_CAP", default="300"))        # ...and at most this many posts per channel
STRICT_DIST = float(_env("STRICT_DIST", default="0.30"))   # "same product" (cosine distance of the photo AI: 0 = identical)
LOOSE_DIST = float(_env("LOOSE_DIST", default="0.42"))     # "similar product"
SAME_COLOUR = float(_env("SAME_COLOUR", default="0.5"))
OTP_TTL = 600
PAGE_SIZE = 40


def check_config() -> None:
    missing = [n for n, v in (
        ("TELEGRAM_API_ID", API_ID), ("TELEGRAM_API_HASH", API_HASH), ("SUPABASE_URL", SUPABASE_URL),
        ("SUPABASE_SECRET_KEY", SUPABASE_KEY), ("SESSION_ENC_KEY", ENC_KEY)) if not v]
    if missing:
        raise RuntimeError("Missing environment variables: " + ", ".join(missing))
    Fernet(ENC_KEY.encode())


# --------------------------------------------------------------------------- helpers
def enc(s: str) -> str:
    return Fernet(ENC_KEY.encode()).encrypt(s.encode()).decode()


def dec(s: str) -> Optional[str]:
    try:
        return Fernet(ENC_KEY.encode()).decrypt(s.encode()).decode()
    except (InvalidToken, ValueError):
        return None


sb: Optional[Client] = None
http: Optional[httpx.AsyncClient] = None


async def run(fn, *a, **kw):
    """Run a blocking call (supabase-py, image maths) off the event loop."""
    return await asyncio.to_thread(fn, *a, **kw)


def tg_link(chat_id: int, username: Optional[str], msg_id: int) -> Optional[str]:
    if username:
        return f"https://t.me/{username}/{msg_id}"
    s = str(chat_id)
    if s.startswith("-100"):
        return f"https://t.me/c/{s[4:]}/{msg_id}"
    return None


def holder_of(m):
    """The photo / video / file object of a message that carries picture previews."""
    for name in ("photo", "document", "video"):
        h = getattr(m, name, None)
        if h is not None and (getattr(h, "sizes", None) or getattr(h, "thumbs", None)):
            return h
    return None


def previews_of(holder) -> list:
    return list(getattr(holder, "sizes", None) or getattr(holder, "thumbs", None) or [])


def stripped_bytes(m) -> Optional[bytes]:
    """Telegram's ~100 byte inline preview. It is already inside the message: free."""
    h = holder_of(m)
    if h is None:
        return None
    for s in previews_of(h):
        if isinstance(s, types.PhotoStrippedSize):
            return bytes(s.bytes)
    return None


def tiny_uri(stripped: Optional[bytes]) -> Optional[str]:
    if not stripped:
        return None
    try:
        return "data:image/jpeg;base64," + base64.b64encode(utils.stripped_photo_to_jpg(stripped)).decode("ascii")
    except Exception:
        return None


def pick_preview(holder):
    """Sharp-enough size for a card (about 320px) - small and quick to download."""
    sized = sorted((s for s in previews_of(holder) if hasattr(s, "w")), key=lambda s: s.w)
    for s in sized:
        if s.w >= 300:
            return s
    return sized[-1] if sized else None


def hex_bytes(v) -> Optional[bytes]:
    """PostgREST returns bytea as '\\x....'."""
    if not v:
        return None
    if isinstance(v, (bytes, bytearray)):
        return bytes(v)
    s = str(v)
    if s.startswith("\\x"):
        s = s[2:]
    try:
        return bytes.fromhex(s)
    except ValueError:
        return None


def to_hex(b: Optional[bytes]) -> Optional[str]:
    return None if b is None else "\\x" + b.hex()


class RateLimiter:
    def __init__(self):
        self.hits: Dict[str, deque] = defaultdict(deque)

    def check(self, key: str, limit: int, window: int) -> None:
        now = time.time()
        q = self.hits[key]
        while q and q[0] < now - window:
            q.popleft()
        if len(q) >= limit:
            wait = int(q[0] + window - now) + 1
            raise HTTPException(429, f"Too many requests. Please wait {wait} seconds and try again.")
        q.append(now)


limiter = RateLimiter()
_auth_cache: Dict[str, tuple] = {}


async def current_user(authorization: Optional[str] = Header(default=None)) -> str:
    """Verify the Supabase access token and return the user id."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Please log in.")
    token = authorization[7:].strip()
    hit = _auth_cache.get(token)
    if hit and hit[1] > time.time():
        return hit[0]
    try:
        r = await http.get(f"{SUPABASE_URL}/auth/v1/user",
                           headers={"Authorization": f"Bearer {token}", "apikey": SUPABASE_KEY})
    except httpx.HTTPError:
        raise HTTPException(503, "Could not check your login. Please try again in a moment.")
    if r.status_code != 200 or not r.json().get("id"):
        raise HTTPException(401, "Your login has expired. Please log in again.")
    uid = r.json()["id"]
    if len(_auth_cache) > 2000:
        _auth_cache.clear()
    _auth_cache[token] = (uid, time.time() + 300)
    return uid


DEAD_SESSION_ERRORS = tuple(
    getattr(errors, n) for n in (
        "AuthKeyUnregisteredError", "AuthKeyInvalidError", "SessionRevokedError",
        "SessionExpiredError", "UserDeactivatedError", "UserDeactivatedBanError") if hasattr(errors, n))


class SessionDead(Exception):
    pass


@dataclass
class ChannelMeta:
    title: str
    username: Optional[str]


@dataclass
class SearchState:
    query: str
    channel_id: Optional[int]
    aiter: object
    cutoff: datetime
    seen: set = field(default_factory=set)
    done: bool = False
    used: float = field(default_factory=time.time)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


# --------------------------------------------------------------------------- per-user worker
class Worker:
    """One Telegram connection per user: live search, thumbnails, photo indexing."""

    def __init__(self, uid: str, session_str: str):
        self.uid = uid
        self.session_str = session_str
        self.client: Optional[TelegramClient] = None
        self.enabled: set = set()
        self.meta: Dict[int, ChannelMeta] = {}
        self.task: Optional[asyncio.Task] = None
        self.stopped = False
        self.searches: Dict[str, SearchState] = {}
        self.msgs: "OrderedDict[tuple, object]" = OrderedDict()
        self.thumbs: "OrderedDict[tuple, bytes]" = OrderedDict()
        self.inflight: Dict[tuple, asyncio.Future] = {}
        self.thumb_sem = asyncio.Semaphore(12)
        self.index_queue: "asyncio.Queue[tuple]" = asyncio.Queue()   # (channel_id, "quick" | "full")
        self.index_queued: set = set()
        self.index_total = 0
        self.index_done = 0
        self.index_tasks: List[asyncio.Task] = []

    # ---- lifecycle
    def start(self):
        self.task = asyncio.create_task(self._supervisor())

    @property
    def alive(self) -> bool:
        return bool(self.client and self.client.is_connected())

    async def stop(self, log_out: bool = False):
        self.stopped = True
        for t in self.index_tasks:
            t.cancel()
        if self.client:
            try:
                await (self.client.log_out() if log_out else self.client.disconnect())
            except Exception:
                pass
        if self.task:
            self.task.cancel()

    async def _supervisor(self):
        backoff = 5
        while not self.stopped:
            try:
                await self._session()
                backoff = 5
            except asyncio.CancelledError:
                raise
            except (SessionDead, *DEAD_SESSION_ERRORS):
                log.warning("[%s] Telegram session is no longer valid", self.uid[:8])
                await run(lambda: sb.table("user_telegram_sessions")
                          .update({"status": "EXPIRED", "session_string": None}).eq("user_id", self.uid).execute())
                return
            except Exception as e:
                log.error("[%s] worker error: %s", self.uid[:8], type(e).__name__)
            if self.stopped:
                return
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300)

    async def _session(self):
        self.client = TelegramClient(
            StringSession(self.session_str), API_ID, API_HASH, device_model="Product Finder Pro",
            app_version="3.0", flood_sleep_threshold=60, connection_retries=10, auto_reconnect=True)
        await self.client.connect()
        if not await self.client.is_user_authorized():
            raise SessionDead()
        self._register_handlers()
        await self.discover()
        await self.load_channels()
        self._start_indexers()
        log.info("[%s] ready: %d channels on", self.uid[:8], len(self.enabled))
        await self.client.run_until_disconnected()

    # ---- channels
    async def discover(self) -> int:
        rows = []
        async for d in self.client.iter_dialogs():
            if not d.is_channel:
                continue
            ent = d.entity
            title = (d.name or "Channel")[:200]
            username = getattr(ent, "username", None)
            self.meta[d.id] = ChannelMeta(title, username)
            rows.append({"user_id": self.uid, "channel_id": d.id, "title": title, "username": username,
                         "is_group": bool(getattr(ent, "megagroup", False))})
        for i in range(0, len(rows), 200):
            chunk = rows[i:i + 200]
            await run(lambda c=chunk: sb.table("user_channels").upsert(c, on_conflict="user_id,channel_id").execute())
        return len(rows)

    async def load_channels(self):
        res = await run(lambda: sb.table("user_channels").select("channel_id,title,username,enabled,index_done")
                        .eq("user_id", self.uid).execute())
        self.enabled = set()
        self._pending_index = []
        self._done_index = set()
        for r in res.data or []:
            cid = int(r["channel_id"])
            self.meta.setdefault(cid, ChannelMeta(r.get("title") or "Channel", r.get("username")))
            if r.get("enabled"):
                self.enabled.add(cid)
                self._pending_index.append(cid)
                if r.get("index_done"):
                    self._done_index.add(cid)

    async def set_enabled(self, cids: List[int], on: bool):
        for cid in cids:
            if on:
                self.enabled.add(cid)
                self.queue_index(cid, ("full",) if cid in self._done_index else ("quick", "full"))
            else:
                self.enabled.discard(cid)

    # ---- searching Telegram (text)
    def _item(self, m, cid: int, partial: bool = False) -> dict:
        meta = self.meta.get(cid)
        if meta is None:
            chat = getattr(m, "chat", None)
            meta = ChannelMeta((getattr(chat, "title", None) or "Channel")[:200], getattr(chat, "username", None))
            self.meta[cid] = meta
        text = m.message or ""
        title, price, status = parse_message(text)
        holder = holder_of(m)
        if holder is not None:
            self.msgs[(cid, m.id)] = m
            while len(self.msgs) > 800:
                self.msgs.popitem(last=False)
        return {
            "id": f"{cid}:{m.id}", "channel_id": cid, "message_id": m.id, "channel": meta.title,
            "title": title, "text": text[:1200], "price": price, "in_stock": status == "IN_STOCK",
            "posted_at": m.date.astimezone(timezone.utc).isoformat(),
            "link": tg_link(cid, meta.username, m.id),
            "has_image": holder is not None, "tiny": tiny_uri(stripped_bytes(m)), "partial": partial,
        }

    def _open_search(self, query: str, channel_id: Optional[int]) -> SearchState:
        if len(self.searches) > 20:
            for k in sorted(self.searches, key=lambda k: self.searches[k].used)[:10]:
                self.searches.pop(k, None)
        it = self.client.iter_messages(channel_id, search=query, limit=None, wait_time=0)
        st = SearchState(query=query, channel_id=channel_id, aiter=it.__aiter__(),
                         cutoff=datetime.now(timezone.utc) - timedelta(days=SEARCH_DAYS))
        return st

    async def _pull(self, st: SearchState, want: int, qwords: List[str], partial: bool = False) -> List[dict]:
        items: List[dict] = []
        while len(items) < want and not st.done:
            try:
                m = await st.aiter.__anext__()
            except StopAsyncIteration:
                st.done = True
                break
            if m.date < st.cutoff:
                st.done = True
                break
            if getattr(m, "action", None):
                continue
            cid = m.chat_id
            if cid not in self.enabled:
                continue
            item = self._item(m, cid, partial)
            key = ranking.dup_key(cid, item["title"], item["price"])
            if key in st.seen:
                continue
            st.seen.add(key)
            item["score"] = ranking.relevance(qwords, item["title"], item["text"])
            items.append(item)
        return items

    async def search(self, query: str, channel_id: Optional[int], search_id: Optional[str]) -> dict:
        if not self.alive:
            for _ in range(40):
                if self.alive:
                    break
                await asyncio.sleep(0.25)
            if not self.alive:
                raise HTTPException(503, "Connecting to Telegram. Please try again in a few seconds.")
        qwords = ranking.query_words(query)
        st = self.searches.get(search_id or "")
        if search_id and st is None:
            raise HTTPException(410, "This search expired. Please search again.")
        first = st is None
        if first:
            st = self._open_search(query, channel_id)
            search_id = uuid.uuid4().hex
            self.searches[search_id] = st
        async with st.lock:
            st.used = time.time()
            try:
                items = await self._pull(st, PAGE_SIZE, qwords)
                if first and len(items) < 10 and len(qwords) > 1:
                    items += await self._partial(st, qwords, channel_id)
            except errors.FloodWaitError as e:
                raise HTTPException(429, f"Telegram asked us to slow down. Try again in {e.seconds} seconds.")
            except HTTPException:
                raise
            except Exception as e:
                log.error("[%s] search failed: %s", self.uid[:8], type(e).__name__)
                raise HTTPException(502, "Telegram search failed. Please try again.")
        items.sort(key=lambda i: (-i["score"], i["posted_at"]), reverse=False)
        items.sort(key=lambda i: (i["partial"], -i["score"]))
        return {"ok": True, "search_id": search_id, "items": items, "done": st.done}

    async def _partial(self, st: SearchState, qwords: List[str], channel_id: Optional[int]) -> List[dict]:
        """Few exact hits for a multi-word query: also look for each word on its own."""
        async def one(w: str) -> List[dict]:
            sub = self._open_search(w, channel_id)
            sub.seen = st.seen
            return await self._pull(sub, 30, qwords, partial=True)

        results = await asyncio.gather(*(one(w) for w in qwords[:4] if len(w) >= 3), return_exceptions=True)
        extra: List[dict] = []
        for r in results:
            if isinstance(r, errors.FloodWaitError):
                raise r
            if isinstance(r, list):
                extra += [i for i in r if ranking.matched_words(qwords, i["title"], i["text"]) >= 1]
        return extra

    # ---- thumbnails
    def _remember(self, key, data: bytes):
        self.thumbs[key] = data
        self.thumbs.move_to_end(key)
        while len(self.thumbs) > 400:
            self.thumbs.popitem(last=False)

    async def thumb(self, cid: int, mid: int) -> Optional[bytes]:
        key = (cid, mid)
        if key in self.thumbs:
            return self.thumbs[key]
        if key in self.inflight:
            return await self.inflight[key]
        fut = asyncio.ensure_future(self._download_thumb(cid, mid))
        self.inflight[key] = fut
        try:
            return await fut
        finally:
            self.inflight.pop(key, None)

    async def _download_thumb(self, cid: int, mid: int) -> Optional[bytes]:
        async with self.thumb_sem:
            if not self.alive:
                return None
            m = self.msgs.get((cid, mid))
            if m is None:
                m = await self.client.get_messages(cid, ids=mid)
            if m is None:
                return None
            holder = holder_of(m)
            if holder is None:
                return None
            size = pick_preview(holder)
            data = await self.client.download_media(m, file=bytes, thumb=size if size is not None else -1)
            if data:
                self._remember((cid, mid), data)
            return data or None

    # ---- photo index
    def _row(self, cid: int, mid: int, date: datetime, text: str, stripped: bytes, d: dict) -> dict:
        title, price, status = parse_message(text)
        return {
            "user_id": self.uid, "channel_id": cid, "message_id": mid,
            "posted_at": date.astimezone(timezone.utc).isoformat(), "title": title[:160],
            "price": price, "in_stock": status == "IN_STOCK",
            "shape_x": d["bx"], "shape_y": d["by"], "shape_m": d["bm"], "has_mask": d["has_mask"],
            "color": to_hex(d["color"]), "tiny": to_hex(stripped), "emb": d.get("emb"),
        }

    async def _save_rows(self, rows: List[dict]):
        for i in range(0, len(rows), 300):
            chunk = rows[i:i + 300]
            try:
                await run(lambda c=chunk: sb.table("photo_index")
                          .upsert(c, on_conflict="user_id,channel_id,message_id").execute())
            except Exception as e:
                log.error("[%s] index save failed: %s", self.uid[:8], str(e)[:160])

    async def _describe(self, batch: List[tuple]) -> List[dict]:
        """batch: (cid, mid, date, text, stripped) -> index rows"""
        if not batch:
            return []
        jpgs = []
        for *_, stripped in batch:
            try:
                jpgs.append(utils.stripped_photo_to_jpg(stripped))
            except Exception:
                jpgs.append(b"")
        descs = await run(vision.describe_and_embed, jpgs)
        return [self._row(c, m, d, t, s, ds) for (c, m, d, t, s), ds in zip(batch, descs) if ds]

    def queue_index(self, cid: int, kinds: tuple = ("quick", "full")):
        """Every new channel gets two jobs: a quick one (last few days, so search works in minutes)
        and a full one (the whole history). Channels that are already fully indexed only catch up."""
        for kind in kinds:
            if (cid, kind) not in self.index_queued:
                self.index_queued.add((cid, kind))
                self.index_total += 1
                self.index_queue.put_nowait((cid, kind))

    def _start_indexers(self):
        for t in self.index_tasks:
            t.cancel()
        self.index_queued.clear()
        self.index_queue = asyncio.Queue()
        self.index_total = self.index_done = 0
        for cid in self._pending_index:      # all quick jobs first, then all full jobs
            if cid not in self._done_index:
                self.queue_index(cid, ("quick",))
        for cid in self._pending_index:
            self.queue_index(cid, ("full",))
        n = len(self.enabled)
        days = INDEX_DAYS if n <= 150 else min(INDEX_DAYS, 30)
        cap = INDEX_MAX_PER_CHANNEL if n <= 200 else min(INDEX_MAX_PER_CHANNEL, 600)
        self.index_tasks = [asyncio.create_task(self._index_worker(days, cap)) for _ in range(max(1, INDEX_CONCURRENCY))]

    async def _index_worker(self, days: int, cap: int):
        while not self.stopped:
            cid, kind = await self.index_queue.get()
            try:
                if cid in self.enabled:
                    if kind == "quick":
                        await self.index_channel(cid, min(QUICK_DAYS, days), min(QUICK_CAP, cap), quick=True)
                    else:
                        await self.index_channel(cid, days, cap)
            except asyncio.CancelledError:
                raise
            except errors.FloodWaitError as e:
                log.warning("[%s] flood wait %ss", self.uid[:8], e.seconds)
                await asyncio.sleep(min(e.seconds + 1, 900))
                self.index_queue.put_nowait((cid, kind))
                continue
            except Exception as e:
                log.error("[%s] index %s failed: %s", self.uid[:8], cid, type(e).__name__)
            self.index_queued.discard((cid, kind))
            self.index_done += 1
            await asyncio.sleep(0.05)

    async def index_channel(self, cid: int, days: int, cap: int, quick: bool = False):
        res = await run(lambda: sb.table("user_channels").select("index_done,indexed_max_id")
                        .eq("user_id", self.uid).eq("channel_id", cid).maybe_single().execute())
        state = getattr(res, "data", None) or {}
        resume = bool(state.get("index_done")) and state.get("indexed_max_id")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        kwargs = {"min_id": int(state["indexed_max_id"])} if resume else {}
        max_id, count, batch, group_text = 0, 0, [], {}
        try:
            async for m in self.client.iter_messages(cid, limit=cap if not resume else None, wait_time=0, **kwargs):
                if m.date < cutoff:
                    break
                max_id = max(max_id, m.id)
                if getattr(m, "action", None):
                    continue
                text = m.message or ""
                if m.grouped_id and text:
                    group_text[m.grouped_id] = text
                s = stripped_bytes(m)
                if s:
                    batch.append((cid, m.id, m.date, text or group_text.get(m.grouped_id, ""), s, m.grouped_id))
                count += 1
                if len(batch) >= 200:
                    await self._flush(batch, group_text)
                    batch = []
        except (errors.ChannelPrivateError, errors.ChannelInvalidError, ValueError):
            log.warning("[%s] channel %s is not readable", self.uid[:8], cid)
            return
        await self._flush(batch, group_text)
        if quick and not resume:   # the deep pass will mark the channel as finished
            log.info("[%s] quick-indexed %s: %d posts", self.uid[:8], cid, count)
            return
        await run(lambda: sb.table("user_channels").update({
            "index_done": True, "indexed_max_id": max_id or state.get("indexed_max_id") or 0,
            "last_synced_at": datetime.now(timezone.utc).isoformat()})
            .eq("user_id", self.uid).eq("channel_id", cid).execute())
        log.info("[%s] indexed %s: %d posts", self.uid[:8], cid, count)

    async def _flush(self, batch: List[tuple], group_text: Dict[int, str]):
        fixed = []
        for cid, mid, date, text, s, gid in batch:  # album photos share the album caption
            fixed.append((cid, mid, date, text or group_text.get(gid, ""), s))
        await self._save_rows(await self._describe(fixed))

    # ---- live updates
    def _register_handlers(self):
        c = self.client

        async def save_one(cid, mid, date, text, m):
            s = stripped_bytes(m)
            if s:
                await self._save_rows(await self._describe([(cid, mid, date, text, s)]))

        @c.on(events.NewMessage())
        async def _new(ev):
            if ev.is_channel and not ev.message.grouped_id and ev.chat_id in self.enabled:
                await save_one(ev.chat_id, ev.message.id, ev.message.date, ev.message.message or "", ev.message)

        @c.on(events.Album)
        async def _album(ev):
            if ev.is_channel and ev.chat_id in self.enabled:
                for m in ev.messages:
                    await save_one(ev.chat_id, m.id, m.date, ev.text or "", m)

        @c.on(events.MessageEdited())
        async def _edit(ev):  # e.g. caption changed to "SOLD OUT"
            if ev.is_channel and ev.chat_id in self.enabled and not ev.message.grouped_id:
                title, price, status = parse_message(ev.message.message or "")
                await run(lambda: sb.table("photo_index").update(
                    {"title": title[:160], "price": price, "in_stock": status == "IN_STOCK"})
                    .eq("user_id", self.uid).eq("channel_id", ev.chat_id).eq("message_id", ev.message.id).execute())

    def index_info(self) -> dict:
        total = max(self.index_total, 0)
        return {"building": total > self.index_done, "done": min(self.index_done, total), "total": total}


workers: Dict[str, Worker] = {}
pending: Dict[str, dict] = {}


async def start_worker(uid: str, session_str: str) -> Worker:
    old = workers.get(uid)
    if old and not old.stopped:
        return old
    w = Worker(uid, session_str)
    workers[uid] = w
    w.start()
    return w


async def get_worker(uid: str) -> Optional[Worker]:
    w = workers.get(uid)
    if w and not w.stopped:
        return w
    res = await run(lambda: sb.table("user_telegram_sessions").select("session_string,status")
                    .eq("user_id", uid).maybe_single().execute())
    row = getattr(res, "data", None)
    if row and row.get("status") == "CONNECTED" and row.get("session_string"):
        s = dec(row["session_string"])
        if s:
            return await start_worker(uid, s)
    return None


async def drop_pending(uid: str):
    info = pending.pop(uid, None)
    if info:
        try:
            await info["client"].disconnect()
        except Exception:
            pass


async def cleanup_loop():
    while True:
        await asyncio.sleep(60)
        now = time.time()
        for uid in [u for u, i in pending.items() if now - i["t"] > OTP_TTL]:
            await drop_pending(uid)
        for w in workers.values():
            for k in [k for k, s in w.searches.items() if now - s.used > 600]:
                w.searches.pop(k, None)


async def keepalive_loop():
    """Render's free plan sleeps after 15 minutes without traffic: ping ourselves."""
    url = _env("RENDER_EXTERNAL_URL")
    if not url:
        return
    while True:
        await asyncio.sleep(600)
        try:
            await http.get(url.rstrip("/") + "/health")
        except Exception:
            pass


# --------------------------------------------------------------------------- app
async def backfill_loop():
    """Gives the photo AI vector to products that were saved before the AI existed (newest first).
    Works only from the preview stored in the database: no Telegram needed."""
    await asyncio.sleep(10)
    if not await run(vision.ai_ready):
        log.warning("photo AI is not available: install onnxruntime")
        return
    while True:
        try:
            res = await run(lambda: sb.table("photo_index").select("user_id,channel_id,message_id,tiny")
                            .is_("emb", "null").not_.is_("tiny", "null").order("posted_at", desc=True).limit(200).execute())
            rows = res.data or []
            if not rows:
                await asyncio.sleep(120)
                continue
            jpgs = []
            for r in rows:
                try:
                    jpgs.append(utils.stripped_photo_to_jpg(hex_bytes(r["tiny"]) or b""))
                except Exception:
                    jpgs.append(b"")
            embs = await run(vision.embed_bytes, jpgs)
            payload = [{"u": r["user_id"], "c": r["channel_id"], "m": r["message_id"],
                        "e": vision.vec_text(e) if e is not None else None} for r, e in zip(rows, embs)]
            await run(lambda: sb.rpc("set_embeddings", {"p_rows": payload}).execute())
            await asyncio.sleep(0.3)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error("backfill failed: %s", str(e)[:160])
            await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global sb, http
    check_config()
    sb = create_client(SUPABASE_URL, SUPABASE_KEY)
    http = httpx.AsyncClient(timeout=10)
    bg = [asyncio.create_task(cleanup_loop()), asyncio.create_task(keepalive_loop()), asyncio.create_task(backfill_loop())]

    async def resume():
        try:
            res = await run(lambda: sb.table("user_telegram_sessions").select("user_id,session_string")
                            .eq("status", "CONNECTED").execute())
            for row in res.data or []:
                s = dec(row.get("session_string") or "")
                if not s:
                    log.warning("[%s] cannot decrypt the session (wrong SESSION_ENC_KEY?)", row["user_id"][:8])
                    continue
                await start_worker(row["user_id"], s)
                await asyncio.sleep(2)
        except Exception as e:
            log.error("resume failed: %s", e)

    bg.append(asyncio.create_task(resume()))
    log.info("Product Finder Pro backend ready")
    yield
    for t in bg:
        t.cancel()
    for w in list(workers.values()):
        await w.stop()
    await http.aclose()


app = FastAPI(title="Product Finder Pro", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=800)
app.add_middleware(
    CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_origin_regex=ORIGIN_REGEX,
    allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["Authorization", "Content-Type"],
    allow_credentials=False, max_age=86400)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("Cache-Control", "no-store")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@app.exception_handler(HTTPException)
async def http_exc(_: Request, exc: HTTPException):
    return JSONResponse({"ok": False, "error": exc.detail}, status_code=exc.status_code)


@app.exception_handler(Exception)
async def any_exc(_: Request, exc: Exception):
    log.error("unhandled: %s", type(exc).__name__)
    return JSONResponse({"ok": False, "error": "Something went wrong on the server. Please try again."}, status_code=500)


class PhoneIn(BaseModel):
    phone: str = Field(min_length=8, max_length=20)


class OtpIn(BaseModel):
    otp: str = Field(min_length=3, max_length=10)


class PwIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class ToggleIn(BaseModel):
    channel_ids: List[int] = Field(default_factory=list, max_length=3000)
    enabled: bool
    all: bool = False


class DisconnectIn(BaseModel):
    purge: bool = True


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=120)
    channel_id: Optional[int] = None
    search_id: Optional[str] = Field(default=None, max_length=64)


class PhotoIn(BaseModel):
    image: str = Field(min_length=100, max_length=900_000)  # base64 / data URI of a small JPEG
    include_similar: bool = False


@app.api_route("/health", methods=["GET", "HEAD"])
@app.api_route("/", methods=["GET", "HEAD"])
async def health():
    return {"ok": True, "status": "OK", "service": "product-finder-pro", "version": 5, "photo_ai": vision.ai_ready()}


# ---- search
@app.post("/search")
async def search(body: SearchIn, uid: str = Depends(current_user)):
    limiter.check(f"search:{uid}", 90, 60)
    w = await get_worker(uid)
    if not w:
        raise HTTPException(400, "Connect your Telegram account first.")
    return await w.search(body.query.strip(), body.channel_id, body.search_id)


@app.post("/search-index")
async def search_index(body: SearchIn, uid: str = Depends(current_user)):
    """Instant first answer from the saved index (Telegram's own search follows and is merged in)."""
    limiter.check(f"sidx:{uid}", 120, 60)
    qwords = ranking.query_words(body.query)
    if not qwords:
        return {"ok": True, "items": []}
    try:
        res = await run(lambda: sb.rpc("search_titles", {
            "p_user": uid, "p_words": qwords, "p_channel": body.channel_id,
            "p_days": SEARCH_DAYS, "p_limit": 120}).execute())
    except Exception as e:
        log.error("title rpc failed: %s", str(e)[:200])
        return {"ok": True, "items": []}   # not fatal: Telegram search still works
    items = []
    for r in res.data or []:
        cid = int(r["channel_id"])
        full = int(r.get("hits") or 0) >= len(qwords)
        items.append({
            "id": f"{cid}:{r['message_id']}", "channel_id": cid, "message_id": int(r["message_id"]),
            "channel": r.get("channel_title") or "Channel", "title": r["title"], "text": "",
            "price": None if r.get("price") is None else float(r["price"]), "in_stock": bool(r["in_stock"]),
            "posted_at": r["posted_at"], "link": tg_link(cid, r.get("channel_username"), int(r["message_id"])),
            "has_image": True, "tiny": tiny_uri(hex_bytes(r.get("tiny"))), "partial": not full,
            "score": ranking.relevance(qwords, r["title"] or "", ""),
        })
    items.sort(key=lambda i: (i["partial"], -i["score"]))
    return {"ok": True, "items": items}


class BrowseIn(BaseModel):
    offset: int = Field(default=0, ge=0, le=200000)
    limit: int = Field(default=60, ge=1, le=100)
    channel_id: Optional[int] = None


@app.post("/browse")
async def browse(body: BrowseIn, uid: str = Depends(current_user)):
    """Home page feed: every saved product, newest first, with the total count."""
    limiter.check(f"browse:{uid}", 120, 60)
    try:
        res = await run(lambda: sb.rpc("browse_index", {
            "p_user": uid, "p_channel": body.channel_id, "p_days": SEARCH_DAYS,
            "p_offset": body.offset, "p_limit": body.limit}).execute())
    except Exception as e:
        log.error("browse rpc failed: %s", str(e)[:200])
        raise HTTPException(502, "Product list is not ready. Run Backend/sql/schema.sql in Supabase SQL Editor, then try again.")
    rows = res.data or []
    items = []
    for r in rows:
        cid = int(r["channel_id"])
        items.append({
            "id": f"{cid}:{r['message_id']}", "channel_id": cid, "message_id": int(r["message_id"]),
            "channel": r.get("channel_title") or "Channel", "title": r["title"], "text": "",
            "price": None if r.get("price") is None else float(r["price"]), "in_stock": bool(r["in_stock"]),
            "posted_at": r["posted_at"], "link": tg_link(cid, r.get("channel_username"), int(r["message_id"])),
            "has_image": True, "tiny": tiny_uri(hex_bytes(r.get("tiny"))), "partial": False, "score": 0,
        })
    total = int(rows[0]["total"]) if rows else None
    return {"ok": True, "items": items, "total": total, "done": len(rows) < body.limit}


@app.get("/thumb")
async def thumb(c: int = Query(...), m: int = Query(...), uid: str = Depends(current_user)):
    limiter.check(f"thumb:{uid}", 1200, 60)
    w = workers.get(uid) or await get_worker(uid)
    if not w:
        raise HTTPException(400, "Connect your Telegram account first.")
    try:
        data = await w.thumb(c, m)
    except errors.FloodWaitError as e:
        raise HTTPException(429, f"Telegram asked us to slow down. Try again in {e.seconds} seconds.")
    except Exception:
        data = None
    if not data:
        raise HTTPException(404, "No picture for this post.")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=604800"})


def _decode_image(s: str) -> bytes:
    if s.startswith("data:"):
        s = s.split(",", 1)[-1]
    try:
        raw = base64.b64decode(s, validate=False)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "That image could not be read.")
    if len(raw) > 600_000:
        raise HTTPException(413, "Image is too large.")
    return raw


@app.post("/photo-search")
async def photo_search(body: PhotoIn, uid: str = Depends(current_user)):
    limiter.check(f"photo:{uid}", 40, 60)
    data = _decode_image(body.image)
    if not vision.ai_ready():
        raise HTTPException(503, "Photo AI is not installed on the server. Add onnxruntime to requirements.txt and redeploy.")
    embs = await run(vision.embed_query_bytes, data)
    descs = await run(vision.describe_bytes, data)
    if not embs or not descs:
        raise HTTPException(422, "This photo has too little detail to match. Try a clearer product photo.")
    desc = descs
    max_dist = LOOSE_DIST if body.include_similar else STRICT_DIST
    try:
        res = await run(lambda: sb.rpc("search_photo_index", {
            "p_user": uid, "p_embs": [vision.vec_text(v) for v in embs],
            "p_max": LOOSE_DIST, "p_days": SEARCH_DAYS, "p_limit": 400}).execute())
    except Exception as e:
        log.error("photo rpc failed: %s", str(e)[:200])
        raise HTTPException(502, "Photo search is not ready. Run Backend/sql/schema.sql in Supabase SQL Editor, then try again.")
    items = build_photo_items(res.data or [], desc, include_similar=body.include_similar)
    pending = 0
    try:   # products whose picture the AI has not looked at yet
        pr = await run(lambda: sb.table("photo_index").select("message_id", count="exact").eq("user_id", uid)
                       .is_("emb", "null").not_.is_("tiny", "null").limit(1).execute())
        pending = int(pr.count or 0)
    except Exception:
        pass
    w = workers.get(uid)
    return {"ok": True, "items": items, "index": w.index_info() if w else {"building": False, "done": 0, "total": 0},
            "pending": pending, "strict": STRICT_DIST, "searched_limit": max_dist}


def build_photo_items(rows: List[dict], desc: dict, include_similar: bool) -> List[dict]:
    out, seen = [], set()
    for r in rows:
        dist = float(r["dist"])
        if dist > (LOOSE_DIST if include_similar else STRICT_DIST):
            continue
        cid = int(r["channel_id"])
        key = ranking.dup_key(cid, r["title"], r.get("price"))
        if key in seen:
            continue
        seen.add(key)
        col = hex_bytes(r.get("color"))
        sim = vision.colour_similarity(desc["color"], col) if col else 0.0
        group = "similar" if dist > STRICT_DIST else ("same" if sim >= SAME_COLOUR else "other")
        out.append({
            "id": f"{cid}:{r['message_id']}", "channel_id": cid, "message_id": int(r["message_id"]),
            "channel": r.get("channel_title") or "Channel", "title": r["title"], "text": "",
            "price": None if r.get("price") is None else float(r["price"]), "in_stock": bool(r["in_stock"]),
            "posted_at": r["posted_at"], "link": tg_link(cid, r.get("channel_username"), int(r["message_id"])),
            "has_image": True, "tiny": tiny_uri(hex_bytes(r.get("tiny"))),
            "match": max(1, min(100, round(100 * (1 - dist)))), "group": group, "colour_sim": round(sim, 2),
        })
    order = {"same": 0, "other": 1, "similar": 2}
    out.sort(key=lambda i: i["posted_at"], reverse=True)                     # newest first ...
    out.sort(key=lambda i: (order[i["group"]], -i["match"]))                 # ... inside each group, best match first
    return out[:150]


# ---- Telegram login
@app.post("/send-otp")
async def send_otp(body: PhoneIn, uid: str = Depends(current_user)):
    limiter.check(f"otp:{uid}", 5, 600)
    phone = re.sub(r"[\s\-()]", "", body.phone)
    if not re.fullmatch(r"\+\d{8,15}", phone):
        raise HTTPException(400, "Enter your number with the country code, for example +919876543210.")
    await drop_pending(uid)
    client = TelegramClient(StringSession(), API_ID, API_HASH, device_model="Product Finder Pro")
    try:
        await client.connect()
        sent = await client.send_code_request(phone)
    except errors.FloodWaitError as e:
        await client.disconnect()
        raise HTTPException(429, f"Telegram asked you to wait {e.seconds // 60 + 1} minutes. Try again later.")
    except errors.PhoneNumberInvalidError:
        await client.disconnect()
        raise HTTPException(400, "Telegram does not accept this phone number.")
    except Exception as e:
        await client.disconnect()
        log.error("send_code failed: %s", type(e).__name__)
        raise HTTPException(502, "Could not reach Telegram. Please try again in a moment.")
    pending[uid] = {"client": client, "phone": phone, "hash": sent.phone_code_hash, "t": time.time()}
    return {"ok": True, "status": "OTP_SENT"}


async def finish_login(uid: str, info: dict):
    client = info["client"]
    if not info.get("phone"):   # QR login: we do not know the number yet
        try:
            me = await client.get_me()
            info["phone"] = ("+" + me.phone) if me and getattr(me, "phone", None) else ""
        except Exception:
            info["phone"] = ""
    session_str = client.session.save()
    await client.disconnect()
    pending.pop(uid, None)
    await run(lambda: sb.table("user_telegram_sessions").upsert({
        "user_id": uid, "phone_number": info["phone"], "session_string": enc(session_str),
        "status": "CONNECTED", "updated_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="user_id").execute())
    old = workers.pop(uid, None)
    if old:
        await old.stop()
    await start_worker(uid, session_str)
    return {"ok": True, "status": "CONNECTED"}


# ---- Telegram login by QR code (no code message needed: Telegram hides codes sent to servers)
QR_WAIT = 20


@app.post("/qr-start")
async def qr_start(uid: str = Depends(current_user)):
    limiter.check(f"qr:{uid}", 12, 600)
    await drop_pending(uid)
    client = TelegramClient(StringSession(), API_ID, API_HASH, device_model="Product Finder Pro")
    try:
        await client.connect()
        qr = await client.qr_login()
    except errors.FloodWaitError as e:
        await client.disconnect()
        raise HTTPException(429, f"Telegram asked you to wait {e.seconds // 60 + 1} minutes. Try again later.")
    except Exception as e:
        await client.disconnect()
        log.error("qr_login failed: %s", type(e).__name__)
        raise HTTPException(502, "Could not reach Telegram. Please try again in a moment.")
    pending[uid] = {"client": client, "qr": qr, "phone": "", "t": time.time()}
    return {"ok": True, "status": "WAITING", "url": qr.url}


@app.post("/qr-check")
async def qr_check(uid: str = Depends(current_user)):
    """Long-poll (about 20 s): returns as soon as the QR was scanned, or WAITING (with a fresh QR if it expired)."""
    limiter.check(f"qrc:{uid}", 120, 600)
    info = pending.get(uid)
    if not info or "qr" not in info:
        raise HTTPException(400, "This login expired. Please start again.")
    qr = info["qr"]
    info["t"] = time.time()
    try:
        await qr.wait(timeout=QR_WAIT)
    except asyncio.TimeoutError:
        try:
            if qr.expires and qr.expires <= datetime.now(timezone.utc) + timedelta(seconds=3):
                await qr.recreate()
        except Exception as e:
            log.error("qr recreate failed: %s", type(e).__name__)
            await drop_pending(uid)
            raise HTTPException(502, "The QR code could not be renewed. Please start again.")
        return {"ok": True, "status": "WAITING", "url": qr.url}
    except errors.SessionPasswordNeededError:
        return {"ok": True, "status": "NEED_2FA"}
    except errors.FloodWaitError as e:
        raise HTTPException(429, f"Telegram asked you to wait {e.seconds // 60 + 1} minutes.")
    except Exception as e:
        log.error("qr wait failed: %s", type(e).__name__)
        await drop_pending(uid)
        raise HTTPException(400, "Login failed. Please start again.")
    return await finish_login(uid, info)


@app.post("/verify-otp")
async def verify_otp(body: OtpIn, uid: str = Depends(current_user)):
    limiter.check(f"verify:{uid}", 10, 600)
    info = pending.get(uid)
    if not info:
        raise HTTPException(400, "This login expired. Please request a new code.")
    try:
        await info["client"].sign_in(phone=info["phone"], code=body.otp.strip(), phone_code_hash=info["hash"])
    except errors.SessionPasswordNeededError:
        info["t"] = time.time()
        return {"ok": True, "status": "NEED_2FA"}
    except errors.PhoneCodeInvalidError:
        raise HTTPException(400, "That code is wrong. Please check it and try again.")
    except errors.PhoneCodeExpiredError:
        await drop_pending(uid)
        raise HTTPException(400, "That code has expired. Please request a new one.")
    except errors.FloodWaitError as e:
        raise HTTPException(429, f"Telegram asked you to wait {e.seconds // 60 + 1} minutes.")
    except Exception as e:
        log.error("sign_in failed: %s", type(e).__name__)
        raise HTTPException(400, "Login failed. Please request a new code.")
    return await finish_login(uid, info)


@app.post("/verify-2fa")
async def verify_2fa(body: PwIn, uid: str = Depends(current_user)):
    limiter.check(f"2fa:{uid}", 6, 600)
    info = pending.get(uid)
    if not info:
        raise HTTPException(400, "This login expired. Please request a new code.")
    try:
        await info["client"].sign_in(password=body.password)
    except errors.PasswordHashInvalidError:
        raise HTTPException(400, "That 2-step verification password is wrong.")
    except errors.FloodWaitError as e:
        raise HTTPException(429, f"Telegram asked you to wait {e.seconds // 60 + 1} minutes.")
    except Exception as e:
        log.error("2fa failed: %s", type(e).__name__)
        raise HTTPException(400, "Password check failed.")
    return await finish_login(uid, info)


# ---- status / channels
@app.get("/status")
async def status(uid: str = Depends(current_user)):
    res = await run(lambda: sb.table("user_telegram_sessions").select("phone_number,status")
                    .eq("user_id", uid).maybe_single().execute())
    row = getattr(res, "data", None) or {}
    st = row.get("status") or "NONE"
    phone = row.get("phone_number") or ""
    masked = (phone[:3] + "•" * max(0, len(phone) - 7) + phone[-4:]) if len(phone) > 7 else ""
    w = workers.get(uid)
    if st == "CONNECTED" and not (w and not w.stopped):
        w = await get_worker(uid)
    ch = await run(lambda: sb.table("user_channels").select("enabled").eq("user_id", uid).execute())
    rows = ch.data or []
    return {"ok": True, "status": st, "phone": masked, "worker": bool(w and w.alive),
            "channels_total": len(rows), "channels_enabled": sum(1 for r in rows if r["enabled"]),
            "index": w.index_info() if w else {"building": False, "done": 0, "total": 0}}


@app.get("/channels")
async def channels(uid: str = Depends(current_user)):
    res = await run(lambda: sb.table("user_channels").select("channel_id,title,username,is_group,enabled")
                    .eq("user_id", uid).order("title").limit(5000).execute())
    return {"ok": True, "channels": res.data or []}


@app.post("/channels/refresh")
async def channels_refresh(uid: str = Depends(current_user)):
    limiter.check(f"refresh:{uid}", 10, 600)
    w = await get_worker(uid)
    if not w:
        raise HTTPException(400, "Connect your Telegram account first.")
    for _ in range(40):
        if w.alive:
            break
        await asyncio.sleep(0.5)
    if not w.alive:
        raise HTTPException(503, "Still connecting to Telegram. Try again in 10 seconds.")
    n = await w.discover()
    await w.load_channels()
    for cid in w._pending_index:
        w.queue_index(cid, ("full",) if cid in w._done_index else ("quick", "full"))
    return {"ok": True, "count": n}


@app.post("/channels/toggle")
async def channels_toggle(body: ToggleIn, uid: str = Depends(current_user)):
    w = await get_worker(uid)
    if not w:
        raise HTTPException(400, "Connect your Telegram account first.")
    if body.all:
        await run(lambda: sb.table("user_channels").update({"enabled": body.enabled}).eq("user_id", uid).execute())
        ids = list(w.meta.keys())
    else:
        ids = list(set(body.channel_ids))
        if not ids:
            raise HTTPException(400, "No channels selected.")
        for i in range(0, len(ids), 200):
            part = ids[i:i + 200]
            await run(lambda p=part: sb.table("user_channels").update({"enabled": body.enabled})
                      .eq("user_id", uid).in_("channel_id", p).execute())
    await w.set_enabled(ids, body.enabled)
    return {"ok": True}


async def purge_user(uid: str, cids: List[int]):
    for cid in cids:
        try:
            await run(lambda c=cid: sb.table("photo_index").delete().eq("user_id", uid).eq("channel_id", c).execute())
        except Exception:
            pass
    try:
        await run(lambda: sb.table("photo_index").delete().eq("user_id", uid).execute())
    except Exception:
        pass


@app.post("/disconnect")
async def disconnect(body: DisconnectIn, uid: str = Depends(current_user)):
    await drop_pending(uid)
    w = workers.pop(uid, None)
    cids = list(w.meta.keys()) if w else []
    if w is None:
        row = await run(lambda: sb.table("user_telegram_sessions").select("session_string")
                        .eq("user_id", uid).maybe_single().execute())
        s = dec((getattr(row, "data", None) or {}).get("session_string") or "")
        if s:
            w = Worker(uid, s)
            w.client = TelegramClient(StringSession(s), API_ID, API_HASH)
            try:
                await w.client.connect()
            except Exception:
                pass
    if w:
        await w.stop(log_out=True)  # also removes this app from Telegram > Settings > Devices
    if not cids:
        res = await run(lambda: sb.table("user_channels").select("channel_id").eq("user_id", uid).limit(5000).execute())
        cids = [int(r["channel_id"]) for r in res.data or []]
    await run(lambda: sb.table("user_telegram_sessions").delete().eq("user_id", uid).execute())
    await run(lambda: sb.table("user_channels").delete().eq("user_id", uid).execute())
    if body.purge:
        asyncio.create_task(purge_user(uid, cids))
    return {"ok": True}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "10000")), log_level="info")
