import { supabase } from './supabase';

const DEFAULT_BASE = 'https://telegram-product-sync.onrender.com';
const KEY = 'pfp-backend';

const clean = (u) => (u || '').trim().replace(/\/+$/, '');
const fromEnv = () => clean(import.meta.env.VITE_BACKEND_URL) || DEFAULT_BASE;
function stored() { try { return clean(localStorage.getItem(KEY)); } catch { return ''; } }

// The server address can be fixed inside the app (Account > Server), no rebuild needed.
export const getBase = () => stored() || fromEnv();
export function setBase(url) {
  const u = clean(url);
  try { u ? localStorage.setItem(KEY, u) : localStorage.removeItem(KEY); } catch { /* private mode */ }
}
export const defaultBase = fromEnv;

export class ApiError extends Error {
  constructor(message, status = 0, code = '') {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const OFFLINE = 'Cannot reach the server. It may be waking up (free plan, up to 40 seconds), or ALLOWED_ORIGINS on the server does not include this website.';
const WRONG = (url) => `This address is not the Product Finder server: ${url}. Put your Render backend URL in Account > Server.`;

async function token(force = false) {
  if (force) {
    const { data } = await supabase.auth.refreshSession();
    if (data?.session?.access_token) return data.session.access_token;
  }
  const { data } = await supabase.auth.getSession();
  const t = data?.session?.access_token;
  if (!t) throw new ApiError('Your login has expired. Please log in again.', 401, 'LOGIN');
  return t;
}

async function once(path, { method = 'GET', body, signal, timeout = 45000, raw = false, fresh = false } = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  signal?.addEventListener('abort', () => ctrl.abort(), { once: true });
  const base = getBase();
  try {
    const res = await fetch(`${base}${path}`, {
      method,
      headers: { Authorization: `Bearer ${await token(fresh)}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
    });
    if (raw) {
      if (!res.ok) throw new ApiError('No picture', res.status);
      return res.blob();
    }
    let json = null;
    try { json = await res.json(); } catch { /* not json */ }
    // a real answer from our server is always JSON with an "ok" field; anything else = wrong address (405 / 404 from a website)
    if (json === null || typeof json !== 'object' || !('ok' in json)) throw new ApiError(WRONG(base), res.status, 'WRONG_SERVER');
    if (!res.ok || json.ok === false) throw new ApiError(json.error || `Server error (${res.status})`, res.status);
    return json;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    if (signal?.aborted) throw new ApiError('cancelled', -1);
    throw new ApiError(OFFLINE, 0, 'OFFLINE');
  } finally {
    clearTimeout(timer);
  }
}

// one automatic retry: a sleeping free server, or an access token that just needed refreshing
async function call(path, opts = {}) {
  try {
    return await once(path, opts);
  } catch (e) {
    if (e.status === 401 && !opts.fresh && e.code !== 'LOGIN') return once(path, { ...opts, fresh: true });
    if (e.status !== 0 || opts.noRetry) throw e;
    await new Promise((r) => setTimeout(r, 3500));
    return once(path, { ...opts, timeout: 60000 });
  }
}

export const api = {
  wake: () => fetch(`${getBase()}/health`, { cache: 'no-store' }).catch(() => {}),
  // is this address really our server?  -> { ok, reason }
  async ping() {
    const base = getBase();
    try {
      const r = await fetch(`${base}/health`, { cache: 'no-store' });
      const j = await r.json().catch(() => null);
      if (j?.service === 'product-finder-pro') return { ok: true, base };
      return { ok: false, base, reason: WRONG(base) };
    } catch { return { ok: false, base, reason: OFFLINE }; }
  },
  status: () => call('/status'),
  channels: () => call('/channels'),
  refreshChannels: () => call('/channels/refresh', { method: 'POST', timeout: 90000 }),
  toggleChannels: (channel_ids, enabled, all = false) => call('/channels/toggle', { method: 'POST', body: { channel_ids, enabled, all } }),
  search: (query, { channelId, searchId, signal } = {}) =>
    call('/search', { method: 'POST', body: { query, channel_id: channelId || null, search_id: searchId || null }, signal }),
  browse: (offset, { channelId, signal } = {}) =>
    call('/browse', { method: 'POST', body: { offset, limit: 60, channel_id: channelId || null }, signal, timeout: 30000 }),
  searchIndex: (query, { channelId, signal } = {}) =>
    call('/search-index', { method: 'POST', body: { query, channel_id: channelId || null }, signal, noRetry: true, timeout: 15000 }),
  photoSearch: (image, includeSimilar, signal) =>
    call('/photo-search', { method: 'POST', body: { image, include_similar: includeSimilar }, signal }),
  thumb: (c, m, signal) => once(`/thumb?c=${c}&m=${m}`, { raw: true, signal, timeout: 30000 }),
  qrStart: () => once('/qr-start', { method: 'POST' }),
  qrCheck: (signal) => once('/qr-check', { method: 'POST', signal, timeout: 40000 }),
  sendOtp: (phone) => call('/send-otp', { method: 'POST', body: { phone }, noRetry: true }),
  verifyOtp: (otp) => once('/verify-otp', { method: 'POST', body: { otp } }),
  verify2fa: (password) => once('/verify-2fa', { method: 'POST', body: { password } }),
  disconnect: (purge) => call('/disconnect', { method: 'POST', body: { purge }, noRetry: true, timeout: 90000 }),
};
