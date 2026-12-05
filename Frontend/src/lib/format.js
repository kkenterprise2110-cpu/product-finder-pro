const inr0 = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 });
const inr2 = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 2 });

export function formatPrice(p) {
  if (p === null || p === undefined) return null;
  const n = Number(p);
  return Number.isInteger(n) ? inr0.format(n) : inr2.format(n);
}

export function timeAgo(iso) {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return 'just now';
  const m = s / 60;
  if (m < 60) return `${Math.floor(m)}m ago`;
  const h = m / 60;
  if (h < 24) return `${Math.floor(h)}h ago`;
  const d = h / 24;
  if (d < 30) return `${Math.floor(d)}d ago`;
  return new Date(iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });
}

export function sortItems(items, sort) {
  const a = [...items];
  if (sort === 'price_asc') a.sort((x, y) => (x.price ?? Infinity) - (y.price ?? Infinity));
  else if (sort === 'price_desc') a.sort((x, y) => (y.price ?? -Infinity) - (x.price ?? -Infinity));
  else if (sort === 'new') a.sort((x, y) => new Date(y.posted_at) - new Date(x.posted_at));
  return a; // 'match' keeps the server order
}

// same channel + same wording + same price = the same product posted again
export const dupKey = (i) =>
  `${i.channel_id}|${(i.title || '').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '').slice(0, 80)}|${i.price == null ? '' : Math.trunc(i.price)}`;

const rank = (a, b) => (Number(!!a.partial) - Number(!!b.partial)) || ((b.score || 0) - (a.score || 0)) || (new Date(b.posted_at) - new Date(a.posted_at));

// Join the instant answer from the saved index with Telegram's own answer. Telegram wins when both have the post.
export function mergeItems(...lists) {
  const byId = new Map();
  for (const list of lists) for (const i of list) byId.set(i.id, { ...(byId.get(i.id) || {}), ...i });
  const seen = new Set();
  return [...byId.values()].sort(rank).filter((i) => { const k = dupKey(i); if (seen.has(k)) return false; seen.add(k); return true; });
}

// Add a later page after what is already on screen, without reshuffling it.
export function appendItems(old, more) {
  const ids = new Set(old.map((i) => i.id)), keys = new Set(old.map(dupKey));
  return [...old, ...more.filter((i) => !ids.has(i.id) && !keys.has(dupKey(i)))];
}
