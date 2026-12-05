"""Photo fingerprints for "same product, other colours" search.

Why not a normal image hash?  A colour change flips brightness, so brightness
based hashes (dHash/pHash) treat a gold and a green item as different products.
These fingerprints describe the SHAPE of the product instead:

  * bx / by : where are there strong horizontal / vertical edges   (256 bits each)
  * bm      : silhouette of the product against its plain background (256 bits)
  * color   : a small hue histogram, only used to put "same colour" first

Everything is computed from a tiny 40px preview, so the very same code works on
(a) the ~100 byte preview that Telegram embeds in every photo message (no download
needed => the whole channel history can be indexed fast) and (b) the photo the
user uploads in the search box.
"""
import io
import os
import threading
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image, ImageOps

SIDE = 32           # analysis grid
POOL = 16           # fingerprint grid (POOL x POOL = 256 bits)
BITS = POOL * POOL
PREVIEW = 40        # Telegram's own preview is about this big

_HUE_BINS = 12
COLOR_LEN = 16      # 12 hues + dark + grey + white (+1 spare)


def _to_bits(mask: np.ndarray) -> str:
    return "".join("1" if v else "0" for v in mask.reshape(-1))


def _pool2(a: np.ndarray) -> np.ndarray:
    """32x32 -> 16x16 by 2x2 averaging."""
    return a.reshape(POOL, 2, POOL, 2).mean(axis=(1, 3))


def prepare(img: Image.Image) -> np.ndarray:
    """Any image -> 32x32x3 float array, made to look like Telegram's tiny preview."""
    img = ImageOps.exif_transpose(img).convert("RGB")
    w, h = img.size
    if max(w, h) > PREVIEW:
        s = PREVIEW / max(w, h)
        if max(w, h) > PREVIEW * 8:  # cheap first shrink for big uploads
            img = img.resize((max(1, w // 4), max(1, h // 4)), Image.BOX)
            w, h = img.size
            s = PREVIEW / max(w, h)
        img = img.resize((max(1, round(w * s)), max(1, round(h * s))), Image.BOX)
    img = img.resize((SIDE, SIDE), Image.BILINEAR)
    return np.asarray(img, dtype=np.float32)


def _colour_edges(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Edge strength using all colour channels, so gold-vs-white and green-vs-white both count."""
    k = np.pad(rgb, ((1, 1), (1, 1), (0, 0)), mode="edge")
    blur = (k[:-2, 1:-1] + k[2:, 1:-1] + k[1:-1, :-2] + k[1:-1, 2:] + 4 * k[1:-1, 1:-1]) / 8.0
    p = np.pad(blur, ((1, 1), (1, 1), (0, 0)), mode="edge")
    gx = p[1:-1, 2:] - p[1:-1, :-2]
    gy = p[2:, 1:-1] - p[:-2, 1:-1]
    return np.sqrt((gx ** 2).sum(axis=2)), np.sqrt((gy ** 2).sum(axis=2))


def _edge_bits(e: np.ndarray) -> Tuple[str, float]:
    pooled = _pool2(e)
    peak = float(pooled.max())
    if peak < 6.0:  # flat picture: no structure to describe
        return "0" * BITS, peak
    thr = max(float(np.percentile(pooled, 60)), peak * 0.12, 3.0)
    return _to_bits(pooled > thr), peak


def _foreground(rgb: np.ndarray) -> Tuple[Optional[np.ndarray], float]:
    """Silhouette of the product when the background is plain; None otherwise."""
    ring = np.concatenate([
        rgb[:2].reshape(-1, 3), rgb[-2:].reshape(-1, 3),
        rgb[2:-2, :2].reshape(-1, 3), rgb[2:-2, -2:].reshape(-1, 3),
    ])
    bg = np.median(ring, axis=0)
    spread = float(np.linalg.norm(ring - bg, axis=1).mean())
    if spread > 22.0:
        return None, spread
    d = np.linalg.norm(rgb - bg, axis=2)
    thr = max(38.0, 2.5 * spread + 14.0)
    fg = d > thr
    frac = float(fg.mean())
    if frac < 0.04 or frac > 0.88:
        return None, spread
    return fg, spread


def _colour(rgb: np.ndarray, fg: Optional[np.ndarray]) -> bytes:
    """Hue histogram of the product pixels (or the centre of the picture)."""
    if fg is not None:
        px = rgb[fg]
    else:
        c = SIDE // 4
        px = rgb[c:-c, c:-c].reshape(-1, 3)
    if len(px) == 0:
        px = rgb.reshape(-1, 3)
    im = Image.fromarray(px.reshape(1, -1, 3).astype(np.uint8), "RGB").convert("HSV")
    hsv = np.asarray(im, dtype=np.float32).reshape(-1, 3)
    h, s, v = hsv[:, 0] / 255.0, hsv[:, 1] / 255.0, hsv[:, 2] / 255.0
    hist = np.zeros(COLOR_LEN, dtype=np.float32)
    dark = v < 0.22
    grey = (~dark) & (s < 0.16)
    hist[12] = dark.sum()
    hist[13] = (grey & (v <= 0.78)).sum()
    hist[14] = (grey & (v > 0.78)).sum()
    col = ~(dark | grey)
    if col.any():
        idx = (np.floor(h[col] * _HUE_BINS + 0.5).astype(int)) % _HUE_BINS
        hist[:_HUE_BINS] = np.bincount(idx, weights=s[col], minlength=_HUE_BINS)
    total = float(hist.sum()) or 1.0
    return bytes(np.clip(np.round(hist / total * 255.0), 0, 255).astype(np.uint8))


def describe(img: Image.Image) -> Optional[dict]:
    """Fingerprint of one picture, or None when the picture has no usable structure."""
    rgb = prepare(img)
    ex, ey = _colour_edges(rgb)
    bx, px = _edge_bits(ex)
    by, py = _edge_bits(ey)
    if max(px, py) < 6.0:
        return None
    fg, _ = _foreground(rgb)
    return {
        "bx": bx, "by": by,
        "bm": _to_bits(_pool2(fg.astype(np.float32)) > 0.5) if fg is not None else "0" * BITS,
        "has_mask": fg is not None,
        "color": _colour(rgb, fg),
    }


def describe_variants(img: Image.Image) -> List[dict]:
    """The customer's photo may be framed a little tighter or wider than the channel's photo of the same
    product, so we also fingerprint a zoomed-in and a zoomed-out copy. The best one counts."""
    img = ImageOps.exif_transpose(img).convert("RGB")
    w, h = img.size
    out = []
    first = describe(img)
    if first is None:
        return out
    out.append(first)
    try:
        cx, cy = w * 0.07, h * 0.07
        zin = describe(img.crop((round(cx), round(cy), round(w - cx), round(h - cy))))
        if zin:
            out.append(zin)
        bg = tuple(int(v) for v in np.median(np.asarray(img.resize((16, 16)), dtype=np.float32).reshape(-1, 3), axis=0))
        pad_w, pad_h = round(w * 0.14), round(h * 0.14)
        canvas = Image.new("RGB", (w + 2 * pad_w, h + 2 * pad_h), bg)
        canvas.paste(img, (pad_w, pad_h))
        zout = describe(canvas)
        if zout:
            out.append(zout)
    except Exception:
        pass
    return out


def describe_variants_bytes(data: bytes) -> List[dict]:
    try:
        return describe_variants(Image.open(io.BytesIO(data)))
    except Exception:
        return []


def describe_bytes(data: bytes) -> Optional[dict]:
    try:
        return describe(Image.open(io.BytesIO(data)))
    except Exception:
        return None


def describe_many(blobs: List[bytes]) -> List[Optional[dict]]:
    return [describe_bytes(b) for b in blobs]


# ------------------------------------------------------------------ comparing (Python side)
def hamming(a: str, b: str) -> int:
    return bin(int(a, 2) ^ int(b, 2)).count("1")


def shape_distance(q: dict, r: dict) -> float:
    """0 = identical shape, ~0.5 = unrelated. Same rule as the SQL function."""
    use_mask = q["has_mask"] and r["has_mask"]
    bits = hamming(q["bx"], r["bx"]) + hamming(q["by"], r["by"])
    total = 2 * BITS
    if use_mask:
        bits += hamming(q["bm"], r["bm"])
        total += BITS
    return bits / total


def _smooth(h: np.ndarray) -> np.ndarray:
    hue = h[:_HUE_BINS]
    sm = 0.5 * hue + 0.25 * np.roll(hue, 1) + 0.25 * np.roll(hue, -1)
    return np.concatenate([sm, h[_HUE_BINS:]])


def colour_similarity(a: bytes, b: bytes) -> float:
    """0..1, 1 = same colour mix (Bhattacharyya coefficient on smoothed histograms)."""
    pa = _smooth(np.frombuffer(a, dtype=np.uint8).astype(np.float32))
    pb = _smooth(np.frombuffer(b, dtype=np.uint8).astype(np.float32))
    pa, pb = pa / (pa.sum() or 1), pb / (pb.sum() or 1)
    return float(np.sqrt(pa * pb).sum())


# ------------------------------------------------------------------ photo AI (embeddings)
# A small neural network (MobileNetV2, 2 MB, runs on the CPU) turns every picture into 256 numbers that describe
# WHAT is in it (a folding stool with a carry bag), not which colour or where things sit. Two pictures of the same
# product - black or beige, mirrored, a bit closer - end up very close to each other.
# Colour is removed on purpose (grey-scale + auto contrast); the old colour histogram is only used to sort
# "same colour" before "other colours".
MODEL_DIR = Path(__file__).resolve().parent / "models"
EMB_DIM = 256
EMB_SIZE = 128                      # network input (the previews are only ~40px, more would add nothing)
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
_ai = {"sess": None, "proj": None, "tried": False}
_ai_lock = threading.Lock()


def _load_ai() -> bool:
    with _ai_lock:
        if _ai["sess"] is not None:
            return True
        if _ai["tried"]:
            return False
        _ai["tried"] = True
        try:
            import onnxruntime as ort
            so = ort.SessionOptions()
            so.intra_op_num_threads = int(os.environ.get("EMB_THREADS", "1"))
            so.inter_op_num_threads = 1
            _ai["sess"] = ort.InferenceSession(str(MODEL_DIR / "mobilenetv2-int8.onnx"), so, providers=["CPUExecutionProvider"])
            _ai["proj"] = np.load(MODEL_DIR / "proj256.npy")
            return True
        except Exception as e:  # missing onnxruntime / model file
            print("photo AI not available:", type(e).__name__, str(e)[:120])
            return False


def ai_ready() -> bool:
    return _load_ai()


def _emb_input(img: Image.Image, flip: bool = False) -> np.ndarray:
    img = ImageOps.exif_transpose(img).convert("RGB")
    w, h = img.size
    if max(w, h) > PREVIEW:                               # look like Telegram's own tiny preview
        if max(w, h) > PREVIEW * 8:
            img = img.resize((max(1, w // 4), max(1, h // 4)), Image.BOX)
            w, h = img.size
        s = PREVIEW / max(w, h)
        img = img.resize((max(1, round(w * s)), max(1, round(h * s))), Image.BOX)
    if flip:
        img = ImageOps.mirror(img)
    img = ImageOps.autocontrast(img.convert("L")).convert("RGB").resize((EMB_SIZE, EMB_SIZE), Image.BILINEAR)
    return ((np.asarray(img, dtype=np.float32) / 255.0 - _MEAN) / _STD).transpose(2, 0, 1)


def embed_images(imgs: List[Optional[Image.Image]], flips: Optional[List[bool]] = None) -> List[Optional[np.ndarray]]:
    """Pictures -> unit vectors of 256 numbers (None where the picture could not be read)."""
    out: List[Optional[np.ndarray]] = [None] * len(imgs)
    if not imgs or not _load_ai():
        return out
    ok, xs = [], []
    for i, im in enumerate(imgs):
        if im is None:
            continue
        try:
            xs.append(_emb_input(im, bool(flips[i]) if flips else False))
            ok.append(i)
        except Exception:
            pass
    for s in range(0, len(xs), 32):
        batch = np.stack(xs[s:s + 32]).astype(np.float32)
        feats = _ai["sess"].run(None, {"input": batch})[0].astype(np.float32).reshape(len(batch), -1) @ _ai["proj"]
        feats /= np.maximum(np.linalg.norm(feats, axis=1, keepdims=True), 1e-9)
        for j, v in enumerate(feats):
            out[ok[s + j]] = v
    return out


def _open(blob: bytes) -> Optional[Image.Image]:
    try:
        im = Image.open(io.BytesIO(blob))
        im.load()
        return im
    except Exception:
        return None


def embed_bytes(blobs: List[bytes]) -> List[Optional[np.ndarray]]:
    return embed_images([_open(b) if b else None for b in blobs])


def embed_query_bytes(data: bytes) -> List[np.ndarray]:
    """The customer's photo plus its mirror image (sellers often flip the layout between colours)."""
    im = _open(data)
    if im is None:
        return []
    vs = embed_images([im, im], [False, True])
    return [v for v in vs if v is not None]


def vec_text(v: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.4f}" for x in v.tolist()) + "]"


def describe_and_embed(blobs: List[bytes]) -> List[Optional[dict]]:
    """Index step: colour/shape fingerprint + AI vector for each preview."""
    descs = describe_many(blobs)
    embs = embed_bytes(blobs) if _load_ai() else [None] * len(blobs)
    for d, e in zip(descs, embs):
        if d is not None:
            d["emb"] = vec_text(e) if e is not None else None
    return descs
