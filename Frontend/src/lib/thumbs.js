// Sharp product pictures are loaded one by one while you scroll (8 at a time),
// and remembered so scrolling back is instant.
import { api } from './api';

const cache = new Map();   // key -> object URL, or null when the post has no picture
const waiting = [];
let active = 0;
const MAX = 8;

export const keyOf = (c, m) => `${c}:${m}`;
export const cachedThumb = (c, m) => cache.get(keyOf(c, m));

function pump() {
  while (active < MAX && waiting.length) {
    const job = waiting.pop(); // newest request first = what is on screen now
    if (job.signal.aborted) { job.resolve(undefined); continue; }
    active++;
    api.thumb(job.c, job.m, job.signal)
      .then((blob) => { const url = URL.createObjectURL(blob); cache.set(job.key, url); job.resolve(url); })
      .catch((e) => { if (e.status === 404) cache.set(job.key, null); job.resolve(null); })
      .finally(() => { active--; pump(); });
  }
}

export function loadThumb(c, m, signal) {
  const key = keyOf(c, m);
  if (cache.has(key)) return Promise.resolve(cache.get(key));
  return new Promise((resolve) => { waiting.push({ c, m, key, signal, resolve }); pump(); });
}
