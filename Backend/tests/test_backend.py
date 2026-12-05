import asyncio, base64, io, os, sys
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from cryptography.fernet import Fernet
os.environ.update(TELEGRAM_API_ID="1", TELEGRAM_API_HASH="a", SUPABASE_URL="https://x.supabase.co",
                  SUPABASE_SECRET_KEY="svc", SESSION_ENC_KEY=Fernet.generate_key().decode(),
                  ALLOWED_ORIGINS="https://app.example.com")
import numpy as np, pytest
from PIL import Image, ImageDraw
import ranking, vision, sync
from fastapi.testclient import TestClient


def product(hue_rgb, shape=0, size=300):
    im = Image.new("RGB", (size, size), "white"); d = ImageDraw.Draw(im)
    if shape == 0: d.ellipse([60, 80, 240, 200], fill=hue_rgb); d.rectangle([130, 200, 170, 260], fill=hue_rgb)
    elif shape == 1: d.rectangle([40, 120, 260, 180], fill=hue_rgb); d.polygon([(40, 120), (150, 40), (260, 120)], fill=hue_rgb)
    else: d.polygon([(150, 30), (270, 250), (30, 250)], fill=hue_rgb); d.ellipse([120, 120, 180, 180], fill="white")
    return im

def jpg(im): b = io.BytesIO(); im.save(b, "JPEG", quality=70); return b.getvalue()

GOLD, GREEN, RED = (212, 175, 55), (30, 140, 60), (200, 30, 40)

def test_ai_colour_variants_match_but_other_products_do_not():
    assert vision.ai_ready()
    q = vision.embed_query_bytes(jpg(product(GOLD, 0)))
    assert len(q) == 2 and q[0].shape == (vision.EMB_DIM,)           # photo + mirror image
    def dist(c, s): return 1 - max(float(v @ w) for v in q for w in vision.embed_bytes([jpg(product(c, s))]))
    for c in (GREEN, RED, GOLD):
        assert dist(c, 0) < sync.STRICT_DIST
    for s in (1, 2):
        assert dist(GOLD, s) > dist(GREEN, 0) + 0.1

def test_colour_similarity_orders_same_colour_first():
    q = vision.describe_bytes(jpg(product(GOLD, 0)))["color"]
    same = vision.colour_similarity(q, vision.describe_bytes(jpg(product((205, 170, 60), 0)))["color"])
    other = vision.colour_similarity(q, vision.describe_bytes(jpg(product(GREEN, 0)))["color"])
    assert same >= sync.SAME_COLOUR > other

def test_blank_photo_is_rejected():
    assert vision.describe_bytes(jpg(Image.new("RGB", (200, 200), "white"))) is None
    assert vision.describe_bytes(b"not an image") is None

def test_set_embeddings_roundtrip_text():
    v = vision.embed_bytes([jpg(product(GOLD, 0))])[0]
    assert abs(float(v @ v) - 1) < 1e-5 and vision.vec_text(v).count(",") == vision.EMB_DIM - 1

def test_fingerprint_shape():
    d = vision.describe_bytes(jpg(product(GOLD)))
    assert len(d["bx"]) == len(d["by"]) == len(d["bm"]) == 256 and len(d["color"]) == vision.COLOR_LEN

def test_relevance_and_dupes():
    q = ranking.query_words("Pencil Box")
    assert ranking.relevance(q, "Space Pencil Box for kids", "") > ranking.relevance(q, "Art set", "free pencil and a box")
    assert ranking.dup_key(1, "Red  Jacket!", 499.0) == ranking.dup_key(1, "red jacket", 499)
    assert ranking.dup_key(1, "Red Jacket", 499) != ranking.dup_key(2, "Red Jacket", 499)

def test_crypto_and_links():
    assert sync.dec(sync.enc("abc")) == "abc" and sync.dec("junk") is None
    assert sync.tg_link(-1001234, "shop", 5) == "https://t.me/shop/5"
    assert sync.tg_link(-1001234, None, 5) == "https://t.me/c/1234/5"
    assert sync.hex_bytes(sync.to_hex(b"\x01\xff")) == b"\x01\xff"

# ------------------------------------------------------------------ API with fakes
class FakeMsg:
    def __init__(self, i, text, days=1, chat=-1001):
        self.id, self.message, self.chat_id, self.grouped_id, self.action = i, text, chat, None, None
        self.date = datetime.now(timezone.utc) - timedelta(days=days)
        self.photo = self.document = self.video = self.chat = None

class FakeIter:
    def __init__(self, msgs): self.msgs = list(msgs)
    def __aiter__(self): return self
    async def __anext__(self):
        if not self.msgs: raise StopAsyncIteration
        return self.msgs.pop(0)

class FakeResp:
    def __init__(self, code, js): self.status_code, self._j = code, js
    def json(self): return self._j

@pytest.fixture
def client(monkeypatch):
    class T:
        def __getattr__(self, k): return lambda *a, **kw: self
        def execute(self): return type("R", (), {"data": RPC_ROWS})()
    class SB:
        def table(self, n): return T()
        def rpc(self, n, p): CALLS.append((n, p)); return T()
    global RPC_ROWS, CALLS
    RPC_ROWS, CALLS = [], []
    monkeypatch.setattr(sync, "create_client", lambda *a: SB())
    async def get(self, url, headers=None):
        return FakeResp(200, {"id": "u1"}) if headers["Authorization"] == "Bearer good" else FakeResp(401, {})
    monkeypatch.setattr(sync.httpx.AsyncClient, "get", get)
    async def noresume(): pass
    sync.limiter.hits.clear(); sync._auth_cache.clear(); sync.workers.clear()
    with TestClient(sync.app) as c:
        yield c

H = {"Authorization": "Bearer good"}

def make_worker(msgs):
    w = sync.Worker("u1", "s")
    w.enabled = {-1001}; w.meta[-1001] = sync.ChannelMeta("Deals", "deals")
    w.client = type("C", (), {"is_connected": lambda s: True, "iter_messages": lambda s, *a, **k: FakeIter(msgs)})()
    sync.workers["u1"] = w
    return w

def test_auth_required(client):
    for p in ("/status", "/channels", "/thumb?c=1&m=1"):
        assert client.get(p).status_code == 401
    assert client.post("/search", json={"query": "x"}).status_code == 401
    assert client.post("/photo-search", json={"image": "a" * 200}).status_code == 401

def test_text_search_ranks_filters_dedupes_and_paginates(client):
    msgs = [FakeMsg(1, "Art set\nfree pencil and a box ₹300"), FakeMsg(2, "Space Pencil Box Rs 180/-"),
            FakeMsg(3, "Space Pencil Box Rs 180/-"),              # exact repost -> dropped
            FakeMsg(4, "Pencil Box blue ₹150", chat=-1999),      # channel switched off -> dropped
            FakeMsg(5, "Old Pencil Box ₹99", days=200)]          # older than 90 days -> stops
    make_worker(msgs)
    r = client.post("/search", json={"query": "pencil box"}, headers=H).json()
    assert r["ok"] and [i["message_id"] for i in r["items"]] == [2, 1] and r["done"] is True
    assert r["items"][0]["price"] == 180 and r["items"][0]["link"] == "https://t.me/deals/2"
    assert client.post("/search", json={"query": "x", "search_id": "nope"}, headers=H).status_code == 410

def test_photo_search_groups_same_colour_first(client):
    q = vision.describe_bytes(jpg(product(GOLD, 0)))
    def row(i, c, dist, title="Eye mask"):
        d = vision.describe_bytes(jpg(product(c, 0)))
        return {"channel_id": -1001, "message_id": i, "posted_at": "2026-11-29T10:00:00+00:00", "title": f"{title} {i}",
                "price": 100 + i, "in_stock": True, "color": sync.to_hex(d["color"]), "tiny": None, "dist": dist,
                "channel_title": "Deals", "channel_username": "deals"}
    RPC_ROWS.extend([row(1, GREEN, 0.02), row(2, GOLD, 0.05), row(3, RED, 0.01), row(4, GOLD, 0.35), row(5, GOLD, 0.01)])
    img = base64.b64encode(jpg(product(GOLD, 0))).decode()
    r = client.post("/photo-search", json={"image": img}, headers=H).json()
    assert [(i["message_id"], i["group"]) for i in r["items"]] == [(5, "same"), (2, "same"), (3, "other"), (1, "other")]
    r2 = client.post("/photo-search", json={"image": img, "include_similar": True}, headers=H).json()
    assert r2["items"][-1]["group"] == "similar" and CALLS[-1][1]["p_user"] == "u1"
    blank = base64.b64encode(jpg(Image.new("RGB", (200, 200), "white"))).decode()
    assert client.post("/photo-search", json={"image": blank}, headers=H).status_code == 422

def test_cors(client):
    ok = client.options("/search", headers={"Origin": "https://app.example.com", "Access-Control-Request-Method": "POST"})
    bad = client.options("/search", headers={"Origin": "https://evil.com", "Access-Control-Request-Method": "POST"})
    assert ok.headers.get("access-control-allow-origin") == "https://app.example.com"
    assert "access-control-allow-origin" not in bad.headers
    vercel = client.options("/search", headers={"Origin": "https://my-app-git-x.vercel.app", "Access-Control-Request-Method": "POST"})
    assert vercel.headers.get("access-control-allow-origin") == "https://my-app-git-x.vercel.app"

def test_health_identifies_the_server(client):
    j = client.get("/health").json()
    assert j["ok"] and j["service"] == "product-finder-pro"

def test_photo_is_sent_as_ai_vectors(client):
    img = base64.b64encode(jpg(product(GOLD, 0))).decode()
    client.post("/photo-search", json={"image": img}, headers=H)
    name, params = CALLS[-1]
    assert name == "search_photo_index" and len(params["p_embs"]) == 2 and params["p_embs"][0].startswith("[") and params["p_embs"][0].count(",") == 255

def test_title_search_from_index(client):
    RPC_ROWS.extend([
        {"channel_id": -1001, "message_id": 7, "posted_at": "2026-11-29T10:00:00+00:00", "title": "Gold eye mask", "price": 120,
         "in_stock": True, "tiny": None, "channel_title": "Deals", "channel_username": "deals", "hits": 2},
        {"channel_id": -1001, "message_id": 8, "posted_at": "2026-11-28T10:00:00+00:00", "title": "Eye cream", "price": 90,
         "in_stock": True, "tiny": None, "channel_title": "Deals", "channel_username": "deals", "hits": 1}])
    r = client.post("/search-index", json={"query": "eye mask"}, headers=H).json()
    assert [(i["message_id"], i["partial"]) for i in r["items"]] == [(7, False), (8, True)]
    assert CALLS[-1][0] == "search_titles" and CALLS[-1][1]["p_words"] == ["eye", "mask"]


def test_qr_login_flow(client, monkeypatch):
    saved = []
    class FakeQR:
        url = "tg://login?token=abc"; expires = datetime.now(timezone.utc) + timedelta(seconds=30); state = "wait"
        async def wait(self, timeout=None):
            if FakeQR.state == "wait": raise asyncio.TimeoutError()
            if FakeQR.state == "2fa": raise sync.errors.SessionPasswordNeededError(None)
        async def recreate(self): self.url = "tg://login?token=new"
    class FakeSess:
        def save(self): return "SESSION"
    class FakeTG:
        def __init__(self, *a, **k): self.session = FakeSess()
        async def connect(self): pass
        async def disconnect(self): pass
        async def qr_login(self): return FakeQR()
        async def get_me(self): return type("U", (), {"phone": "919016081329"})()
        async def sign_in(self, **k): pass
    monkeypatch.setattr(sync, "TelegramClient", FakeTG)
    monkeypatch.setattr(sync, "QR_WAIT", 0.01)
    async def noworker(uid, s): saved.append((uid, s))
    monkeypatch.setattr(sync, "start_worker", noworker)
    assert client.post("/qr-start").status_code == 401
    r = client.post("/qr-start", headers=H).json()
    assert r["status"] == "WAITING" and r["url"].startswith("tg://login")
    assert client.post("/qr-check", headers=H).json()["status"] == "WAITING"
    FakeQR.state = "2fa"
    assert client.post("/qr-check", headers=H).json()["status"] == "NEED_2FA"
    FakeQR.state = "ok"
    assert client.post("/qr-check", headers=H).json()["status"] == "CONNECTED"
    assert saved == [("u1", "SESSION")]
    assert client.post("/qr-check", headers=H).status_code == 400   # nothing pending any more


def test_browse_home_feed(client):
    RPC_ROWS.clear()
    RPC_ROWS.append({"channel_id": -1001, "message_id": 9, "posted_at": "2026-12-01T10:00:00+00:00", "title": "Stool", "price": 500,
                     "in_stock": True, "tiny": None, "channel_title": "Deals", "channel_username": "deals", "total": 1234})
    r = client.post("/browse", json={"offset": 0, "limit": 60}, headers=H).json()
    assert r["total"] == 1234 and r["done"] is True and r["items"][0]["title"] == "Stool"
    assert CALLS[-1][0] == "browse_index" and CALLS[-1][1]["p_limit"] == 60
