"""Text helpers for search results: relevance score, duplicate keys, query words."""
import re
from typing import List

_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def words(s: str) -> List[str]:
    return [w.lower() for w in _WORD.findall(s or "")]


def query_words(q: str) -> List[str]:
    seen, out = set(), []
    for w in words(q):
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out[:6]


def relevance(qwords: List[str], title: str, text: str) -> float:
    """Higher = better. Title hits count most, whole-word hits beat partial hits."""
    if not qwords:
        return 0.0
    t_words = words(title)
    t_set = set(t_words)
    body = (text or "").lower()
    b_set = set(words(body))
    score, hit = 0.0, 0
    for w in qwords:
        if w in t_set:
            score += 4.0
            hit += 1
        elif any(tw.startswith(w) for tw in t_words):
            score += 3.0
            hit += 1
        elif w in b_set:
            score += 2.0
            hit += 1
        elif w in body:
            score += 1.0
            hit += 1
    if hit == len(qwords):
        score += 3.0 * len(qwords)
        if t_words and t_words[: len(qwords)] == qwords:
            score += 2.0
    return score


def matched_words(qwords: List[str], title: str, text: str) -> int:
    blob = f"{title}\n{text}".lower()
    return sum(1 for w in qwords if w in blob)


def dup_key(channel_id: int, title: str, price) -> str:
    """Same channel + same wording + same price = the same product posted again."""
    norm = "".join(words(title))[:80]
    return f"{channel_id}|{norm}|{'' if price is None else int(price)}"
