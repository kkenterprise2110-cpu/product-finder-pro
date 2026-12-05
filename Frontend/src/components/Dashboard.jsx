import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Camera, CircleUserRound, History, Loader2, Megaphone, PackageSearch, RefreshCw, Search, Send, SlidersHorizontal, Smartphone, X } from 'lucide-react';
import { supabase } from '../lib/supabase';
import { api } from '../lib/api';
import { toSmallJpeg } from '../lib/image';
import { cachedThumb } from '../lib/thumbs';
import { appendItems, mergeItems, sortItems } from '../lib/format';
import useInstall from '../hooks/useInstall';
import ProductCard, { CardSkeleton } from './ProductCard.jsx';
import TelegramSheet from './TelegramSheet.jsx';
import ChannelsSheet from './ChannelsSheet.jsx';
import AccountSheet from './AccountSheet.jsx';
import FiltersSheet from './FiltersSheet.jsx';
import ServerFix from './ServerFix.jsx';

const DEFAULT_F = { sort: 'match', min: '', max: '', hideOut: false, priced: false, channel: null };
const EMPTY_FEED = { items: [], total: null, done: false, loading: true, more: false, error: '', errCode: '' };
const EMPTY_TEXT = { items: [], searchId: null, done: true, loading: false, more: false, error: '', ran: false, live: false };

const loadRecent = () => { try { return JSON.parse(localStorage.getItem('pfp-recent') || '[]'); } catch { return []; } };
const saveRecent = (q) => { try { localStorage.setItem('pfp-recent', JSON.stringify([q, ...loadRecent().filter((x) => x !== q)].slice(0, 8))); } catch { /* private mode */ } };

export default function Dashboard({ session }) {
  const install = useInstall();
  const [q, setQ] = useState('');
  const [dq, setDq] = useState('');
  const [f, setF] = useState(DEFAULT_F);
  const [text, setText] = useState(EMPTY_TEXT);
  const [feed, setFeed] = useState(EMPTY_FEED);
  const [photo, setPhoto] = useState(null); // { preview, items, loading, error, similar, index }
  const [sheet, setSheet] = useState(null); // telegram | channels | pick | account | filters
  const [status, setStatus] = useState(null);
  const [statusErr, setStatusErr] = useState('');
  const [statusCode, setStatusCode] = useState('');
  const [hideInstall, setHideInstall] = useState(() => { try { return !!localStorage.getItem('pfp-install-hide'); } catch { return false; } });
  const [version, setVersion] = useState(0);
  const [recent, setRecent] = useState(loadRecent);
  const [toasts, setToasts] = useState([]);
  const fileRef = useRef(null);
  const inputRef = useRef(null);
  const sentinel = useRef(null);
  const reqId = useRef(0);

  const toast = useCallback((msg, isErr) => {
    const id = Math.random();
    setToasts((t) => [...t, { id, msg, isErr }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 3600);
  }, []);

  // ---------------------------------------------------------------- status
  const loadStatus = useCallback(async () => {
    try { setStatus(await api.status()); setStatusErr(''); setStatusCode(''); } catch (e) { setStatusErr(e.message); setStatusCode(e.code || ''); }
  }, []);
  useEffect(() => { api.wake(); loadStatus(); }, [loadStatus]);
  const building = !!status?.index?.building;
  useEffect(() => {
    if (!building) return;
    const t = setInterval(loadStatus, 10000);
    return () => clearInterval(t);
  }, [building, loadStatus]);
  const connected = status?.status === 'CONNECTED';

  // ---------------------------------------------------------------- text search (starts 0.45s after you stop typing)
  useEffect(() => { const t = setTimeout(() => setDq(q.trim()), 450); return () => clearTimeout(t); }, [q]);
  const channelId = f.channel?.channel_id;
  useEffect(() => {
    if (photo) return;
    if (dq.length < 2 || !connected) { reqId.current++; setText(EMPTY_TEXT); return; }
    const id = ++reqId.current;
    const ctrl = new AbortController();
    setText({ ...EMPTY_TEXT, loading: true, live: true });
    // 1) instant answer from the saved index   2) Telegram's own search, merged in when it arrives
    api.searchIndex(dq, { channelId, signal: ctrl.signal }).catch(() => ({ items: [] })).then((r) => {
      if (id !== reqId.current) return;
      setText((s) => (s.tgDone ? s : { ...s, items: mergeItems(s.items, r.items), loading: r.items.length === 0, ran: r.items.length > 0 }));
    });
    api.search(dq, { channelId, signal: ctrl.signal })
      .then((r) => {
        if (id !== reqId.current) return;
        setText((s) => ({ items: mergeItems(s.items, r.items), searchId: r.search_id, done: r.done, loading: false, live: false, tgDone: true, more: false, error: '', ran: true }));
        saveRecent(dq); setRecent(loadRecent());
      })
      .catch((e) => {
        if (e.status === -1 || id !== reqId.current) return;
        setText((s) => (s.items.length ? { ...s, loading: false, live: false, tgDone: true, done: true, error: '' } : { ...EMPTY_TEXT, error: e.message, errCode: e.code, ran: true }));
        if (e.code !== 'WRONG_SERVER') toast(e.message, true);
      });
    return () => ctrl.abort();
  }, [dq, channelId, connected, photo, version, toast]);

  // ---------------------------------------------------------------- home feed (all products, newest first, with the total)
  const browsing = !photo && dq.length < 2;
  useEffect(() => {
    if (!browsing || !connected) return;
    const ctrl = new AbortController();
    setFeed({ ...EMPTY_FEED });
    api.browse(0, { channelId, signal: ctrl.signal })
      .then((r) => setFeed({ items: r.items, total: r.total ?? 0, done: r.done, loading: false, more: false, error: '', errCode: '' }))
      .catch((e) => { if (e.status !== -1) setFeed({ ...EMPTY_FEED, loading: false, done: true, error: e.message, errCode: e.code }); });
    return () => ctrl.abort();
  }, [browsing, connected, channelId, version]);

  const loadFeed = useCallback(async () => {
    if (feed.done || feed.more || feed.loading) return;
    setFeed((s) => ({ ...s, more: true }));
    try {
      const r = await api.browse(feed.items.length, { channelId });
      setFeed((s) => ({ ...s, items: appendItems(s.items, r.items), done: r.done, more: false }));
    } catch (e) { setFeed((s) => ({ ...s, more: false })); toast(e.message, true); }
  }, [feed.done, feed.more, feed.loading, feed.items.length, channelId, toast]);

  const loadMore = useCallback(async () => {
    if (text.done || text.more || text.loading || !text.searchId) return;
    setText((s) => ({ ...s, more: true }));
    try {
      const r = await api.search(dq, { channelId, searchId: text.searchId });
      setText((s) => {
        return { ...s, items: appendItems(s.items, r.items), done: r.done, more: false };
      });
    } catch (e) {
      if (e.status === 410) setVersion((v) => v + 1); else { setText((s) => ({ ...s, more: false })); toast(e.message, true); }
    }
  }, [text.done, text.more, text.loading, text.searchId, dq, channelId, toast]);

  useEffect(() => {
    if (photo || !sentinel.current) return;
    const more = browsing ? loadFeed : loadMore;
    const io = new IntersectionObserver(([e]) => e.isIntersecting && more(), { rootMargin: '700px' });
    io.observe(sentinel.current);
    return () => io.disconnect();
  }, [photo, browsing, loadFeed, loadMore, text.items.length, feed.items.length]);

  // ---------------------------------------------------------------- photo search
  const runPhoto = useCallback(async (source, similar = false, keep = null) => {
    let small = keep;
    try {
      if (!small) small = await toSmallJpeg(source);
    } catch (e) { return toast(e.message || 'Could not read that photo.', true); }
    setPhoto((p) => ({ preview: small, items: similar && p ? p.items : [], loading: true, error: '', similar }));
    try {
      const r = await api.photoSearch(small, similar);
      setPhoto({ preview: small, items: r.items, loading: false, error: '', similar, index: r.index, pending: r.pending || 0 });
    } catch (e) {
      setPhoto({ preview: small, items: [], loading: false, error: e.message, errCode: e.code, similar });
    }
  }, [toast]);

  const onFile = (e) => { const file = e.target.files?.[0]; e.target.value = ''; if (file) runPhoto(file); };
  useEffect(() => {  // paste a copied picture anywhere on the page
    const onPaste = (e) => {
      const file = [...(e.clipboardData?.files || [])].find((x) => x.type.startsWith('image/'));
      if (file) { e.preventDefault(); runPhoto(file); }
    };
    document.addEventListener('paste', onPaste);
    return () => document.removeEventListener('paste', onPaste);
  }, [runPhoto]);

  const findSimilar = (p) => {
    const src = cachedThumb(p.channel_id, p.message_id) || p.tiny;
    if (!src) return toast('Picture is still loading. Try again in a second.', true);
    window.scrollTo({ top: 0, behavior: 'smooth' });
    runPhoto(src);
  };
  const clearPhoto = () => setPhoto(null);

  // ---------------------------------------------------------------- list to show
  const base = photo ? photo.items : browsing ? feed.items : text.items;
  const shown = useMemo(() => {
    const min = f.min ? Number(f.min) : null, max = f.max ? Number(f.max) : null;
    const kept = base.filter((i) => (!f.hideOut || i.in_stock) && (!f.priced || i.price != null)
      && (min == null || (i.price != null && i.price >= min)) && (max == null || (i.price != null && i.price <= max)));
    return sortItems(kept, f.sort);
  }, [base, f]);
  const sections = useMemo(() => {
    if (!photo || f.sort !== 'match') return null;
    const g = { same: [], other: [], similar: [] };
    shown.forEach((i) => g[i.group]?.push(i));
    return g;
  }, [photo, shown, f.sort]);

  const activeFilters = (f.min ? 1 : 0) + (f.max ? 1 : 0) + (f.priced ? 1 : 0) + (f.sort !== 'match' ? 1 : 0) + (f.channel ? 1 : 0);
  const loading = (photo ? photo.loading : browsing ? feed.loading : text.loading) && shown.length === 0;
  const err = photo ? photo.error : browsing ? feed.error : text.error;
  const errCode = photo ? photo.errCode : browsing ? feed.errCode : text.errCode;
  const pct = status?.index?.total ? Math.round((status.index.done / status.index.total) * 100) : 0;
  const showInstall = !install.standalone && !hideInstall && (install.canPrompt || install.ios);
  const chip = statusErr ? { cls: 'warn', text: 'Offline' } : !status ? { cls: 'idle', text: 'Checking' }
    : connected ? { cls: 'ok', text: 'Connected' } : status.status === 'EXPIRED' ? { cls: 'bad', text: 'Reconnect' } : { cls: 'idle', text: 'Connect' };

  const logout = () => supabase.auth.signOut();
  const goSearch = () => { setPhoto(null); setSheet(null); window.scrollTo({ top: 0 }); inputRef.current?.focus(); };
  const card = (p) => <ProductCard key={p.id} p={p} onSimilar={findSimilar} showMatch={!!photo} />;
  const section = (key, title, hint, items) => (items.length ? (<Fragment key={key}>
    <div className="section-h">{title}<small>{items.length}{hint ? ` · ${hint}` : ''}</small></div>{items.map(card)}</Fragment>) : null);

  return (
    <>
      <header className="topbar">
        <div className="topbar-in">
          <div className="brand"><span className="brand-mark"><Search size={17} color="#fff" /></span><span>Product Finder</span></div>
          <div className="grow" />
          <button className={`chip ${chip.cls}`} onClick={() => setSheet('telegram')} aria-label={`Telegram: ${chip.text}`}><span className="dot" />{chip.text}</button>
          <button className="btn hide-sm" onClick={() => setSheet('channels')}><Megaphone size={16} />Channels</button>
          <button className="btn hide-sm" onClick={() => setSheet('account')} aria-label="Account"><CircleUserRound size={17} />Account</button>
        </div>
      </header>

      {building && <div className="buildbar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${Math.max(pct, 4)}%` }} /></div>}
      <div className="page">
        {showInstall && (
          <div className="banner install">
            <Smartphone size={18} />
            <span>{install.canPrompt ? 'Add Product Finder to your home screen' : 'Tap Share, then “Add to Home Screen”'}</span>
            {install.canPrompt && <button className="btn sm primary" onClick={install.install}>Install</button>}
            <button className="icon-btn" style={{ width: 32, height: 32 }} aria-label="Hide"
              onClick={() => { setHideInstall(true); try { localStorage.setItem('pfp-install-hide', '1'); } catch { /* private mode */ } }}><X size={16} /></button>
          </div>
        )}
        <div className="searchbar">
          <div className="search-row">
            <div className="search-box">
              <Search size={18} />
              <input ref={inputRef} type="search" enterKeyHint="search" autoComplete="off" autoCorrect="off" spellCheck="false" value={q} disabled={!!photo}
                onChange={(e) => setQ(e.target.value)} placeholder={photo ? 'Photo search is on' : 'Search any product…'} aria-label="Search products" />
              {q && !photo && <button className="icon-btn clear" onClick={() => { setQ(''); inputRef.current?.focus(); }} aria-label="Clear search"><X size={16} /></button>}
            </div>
            <button className="cam" onClick={() => fileRef.current?.click()} disabled={photo?.loading} aria-label="Search by photo">
              {photo?.loading ? <Loader2 size={22} className="spin" /> : <Camera size={22} />}
            </button>
            <input ref={fileRef} type="file" accept="image/*" hidden onChange={onFile} />
          </div>

          {photo && (
            <div className="photo-card">
              <img src={photo.preview} alt="Your photo" />
              <div className="t">{photo.loading ? 'Looking for the same product…' : `${photo.items.length} match${photo.items.length === 1 ? '' : 'es'} found`}</div>
              <button className="btn sm" onClick={clearPhoto}><X size={14} />Clear</button>
            </div>
          )}

          <div className="chips">
            <button className="pill" onClick={() => setSheet('filters')}><SlidersHorizontal size={14} />Filters{activeFilters ? ` · ${activeFilters}` : ''}</button>
            <button className="pill" aria-pressed={f.hideOut} onClick={() => setF({ ...f, hideOut: !f.hideOut })}>In stock only</button>
            <button className="pill" aria-pressed={f.sort === 'price_asc'} onClick={() => setF({ ...f, sort: f.sort === 'price_asc' ? 'match' : 'price_asc' })}>Cheapest first</button>
            {!photo && <button className="pill" aria-pressed={!!f.channel} onClick={() => setSheet('pick')}><Megaphone size={14} />{f.channel ? f.channel.title.slice(0, 22) : 'All channels'}</button>}
            {f.channel && !photo && <button className="pill" onClick={() => setF({ ...f, channel: null })} aria-label="Clear channel"><X size={14} /></button>}
          </div>
        </div>

        {statusErr && statusCode !== 'WRONG_SERVER' && statusCode !== 'OFFLINE' && <div className="banner warn" role="status"><span>{statusErr}</span><button className="btn sm" onClick={loadStatus}>Retry</button></div>}
        {(statusCode === 'WRONG_SERVER' || statusCode === 'OFFLINE') && <div className="card pad"><ServerFix onFixed={loadStatus} /></div>}
        {status?.status === 'EXPIRED' && <div className="banner warn"><span>Your Telegram login expired.</span><button className="btn sm" onClick={() => setSheet('telegram')}>Reconnect</button></div>}
        {photo && !photo.loading && photo.pending > 0 && <div className="banner">Photo AI is still reading {photo.pending.toLocaleString('en-IN')} products. Tap Refresh in a few minutes for more matches.</div>}
        {building && !photo?.loading && <div className="banner">Getting your channels ready ({pct}%). Recent posts are searchable already; older posts keep being added in the background.</div>}
        {err && errCode !== 'WRONG_SERVER' && <div className="banner warn" role="alert"><span>{err}</span>
          <button className="btn sm" onClick={() => (photo ? runPhoto(null, photo.similar, photo.preview) : setVersion((v) => v + 1))}>Retry</button></div>}

        {loading ? (
          <div className="grid" aria-busy="true">{Array.from({ length: 8 }, (_, i) => <CardSkeleton key={i} />)}</div>
        ) : shown.length > 0 ? (<>
          <div className="meta-row">
            <span>{browsing
              ? <><b>{(feed.total ?? shown.length).toLocaleString('en-IN')}</b> products{base.length !== shown.length ? ` (showing ${shown.length} after filters)` : ''}</>
              : <>{shown.length}{!photo && !text.done ? '+' : ''} result{shown.length === 1 ? '' : 's'}</>}{base.length !== shown.length ? ` (${base.length - shown.length} hidden by filters)` : ''}{!photo && !browsing && text.live ? ' · searching Telegram…' : ''}</span>
            <button className="btn ghost sm" onClick={() => (photo ? runPhoto(null, photo.similar, photo.preview) : setVersion((v) => v + 1))}><RefreshCw size={14} />Refresh</button>
          </div>
          <div className="grid">
            {sections ? (<>
              {section('same', 'Same product, same colour', 'best match first', sections.same)}
              {section('other', 'Same product, other colours', '', sections.other)}
              {section('similar', 'Similar products', '', sections.similar)}
            </>) : shown.map(card)}
          </div>
          {photo && !photo.similar && <div className="more"><button className="btn" onClick={() => runPhoto(null, true, photo.preview)}>Show similar products too</button></div>}
          {!photo && <div ref={sentinel} style={{ height: 1 }} />}
          {!photo && (browsing ? feed.more : text.more) && <div className="more"><Loader2 className="spin" /></div>}
          {!photo && !(browsing ? feed.done || feed.more : text.done || text.more) && <div className="more"><button className="btn" onClick={browsing ? loadFeed : loadMore}>Load more</button></div>}
        </>) : !err && (
          <div className="empty">
            {status && !connected ? (<>
              <div className="ico"><Send size={30} /></div><h2>Connect Telegram</h2>
              <p>Connect your Telegram account once. Then you can search every channel you have joined.</p>
              <button className="btn primary" onClick={() => setSheet('telegram')}><Send size={16} />Connect Telegram</button></>
            ) : photo ? (<>
              <div className="ico"><PackageSearch size={30} /></div><h2>No matching product</h2>
              <p>{building ? 'The photo index is still being built, so some channels are not searched yet.' : 'Try a clearer photo of just the product, or show similar products.'}</p>
              {!photo.similar && <button className="btn" onClick={() => runPhoto(null, true, photo.preview)}>Show similar products</button>}</>
            ) : text.ran ? (<>
              <div className="ico"><PackageSearch size={30} /></div><h2>No results for “{dq}”</h2>
              <p>Try fewer or different words. Check that your channels are turned on.</p>
              <button className="btn" onClick={() => setSheet('channels')}><Megaphone size={16} />Check channels</button></>
            ) : browsing ? (<>
              <div className="ico"><PackageSearch size={30} /></div><h2>No products yet</h2>
              <p>{building ? 'Your channels are still being read. Products appear here as soon as they are ready.' : 'Check that your channels are turned on.'}</p>
              <button className="btn" onClick={() => setSheet('channels')}><Megaphone size={16} />Check channels</button></>
            ) : (<>
              <div className="ico"><Search size={30} /></div><h2>Search your channels</h2>
              <p>Type a product name, or tap the camera to search by photo.</p>
              {recent.length > 0 && <div className="chips" style={{ justifyContent: 'center', flexWrap: 'wrap' }}>
                {recent.map((r) => <button key={r} className="pill" onClick={() => setQ(r)}><History size={13} />{r}</button>)}</div>}</>
            )}
          </div>
        )}
      </div>

      <nav className="tabbar" aria-label="Main">
        <button aria-current={!photo && !sheet} onClick={goSearch}><Search size={22} />Search</button>
        <button aria-current={!!photo} onClick={() => fileRef.current?.click()}><Camera size={22} />Photo</button>
        <button aria-current={sheet === 'channels'} onClick={() => setSheet('channels')}><Megaphone size={22} />Channels</button>
        <button aria-current={sheet === 'account'} onClick={() => setSheet('account')}><CircleUserRound size={22} />Account</button>
      </nav>

      {sheet === 'telegram' && <TelegramSheet status={status} onClose={() => { setSheet(null); loadStatus(); }} onChanged={() => { loadStatus(); setVersion((v) => v + 1); }} />}
      {sheet === 'channels' && <ChannelsSheet connected={connected} onClose={() => { setSheet(null); loadStatus(); }} onConnect={() => setSheet('telegram')} onChanged={() => setVersion((v) => v + 1)} toast={toast} />}
      {sheet === 'pick' && <ChannelsSheet mode="pick" connected={connected} onClose={() => setSheet(null)} onConnect={() => setSheet('telegram')} onChanged={() => {}} toast={toast}
        onPick={(c) => { setF({ ...f, channel: c }); setSheet(null); }} />}
      {sheet === 'filters' && <FiltersSheet f={f} setF={setF} photo={!!photo} onClose={() => setSheet(null)} reset={() => setF(DEFAULT_F)} onChannel={() => setSheet('pick')} />}
      {sheet === 'account' && <AccountSheet email={session.user.email} status={status} install={install} toast={toast} onLogout={logout} onClose={() => setSheet(null)} onTelegram={() => setSheet('telegram')} />}

      <div className="toasts" aria-live="polite">{toasts.map((t) => <div key={t.id} className={`toast${t.isErr ? ' err' : ''}`}>{t.msg}</div>)}</div>
    </>
  );
}
