import { useCallback, useEffect, useMemo, useState } from 'react';
import { Check, Loader2, Megaphone, RefreshCw, Search, Users } from 'lucide-react';
import Sheet from './Sheet.jsx';
import { api } from '../lib/api';

// mode "manage": switch channels on/off.  mode "pick": choose one channel to search in.
export default function ChannelsSheet({ mode = 'manage', connected, onClose, onConnect, onChanged, onPick, toast }) {
  const [rows, setRows] = useState(null);
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    try { setRows((await api.channels()).channels); } catch (e) { toast(e.message, true); setRows([]); }
  }, [toast]);
  useEffect(() => { if (connected) load(); }, [connected, load]);

  const refresh = async () => {
    setRefreshing(true);
    try { const r = await api.refreshChannels(); await load(); toast(`${r.count} channels found.`); onChanged(); }
    catch (e) { toast(e.message, true); } finally { setRefreshing(false); }
  };

  const toggle = async (ids, enabled, all = false) => {
    setBusy(true);
    const set = new Set(ids);
    setRows((r) => r.map((x) => (all || set.has(x.channel_id) ? { ...x, enabled } : x)));
    try { await api.toggleChannels(ids, enabled, all); onChanged(); }
    catch (e) { toast(e.message, true); load(); } finally { setBusy(false); }
  };

  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    return (rows || []).filter((r) => !s || (r.title || '').toLowerCase().includes(s) || (r.username || '').toLowerCase().includes(s));
  }, [rows, q]);
  const on = (rows || []).filter((r) => r.enabled).length;
  const pick = mode === 'pick';

  return (
    <Sheet title={pick ? 'Search in one channel' : 'Channels'} subtitle={rows ? `${on} of ${rows.length} channels are searched` : 'Your Telegram channels'} icon={<Megaphone size={20} />} onClose={onClose}>
      {!connected ? (
        <div className="center"><p className="muted">Connect your Telegram account first.</p><button className="btn primary" onClick={onConnect}>Connect Telegram</button></div>
      ) : !rows ? (
        <div className="center" style={{ padding: 30 }}><Loader2 className="spin" /></div>
      ) : (<>
        <div className="row" style={{ marginBottom: 10 }}>
          <div className="field" style={{ margin: 0, flex: 3 }}><Search size={16} />
            <input className="input" style={{ height: 44 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a channel" aria-label="Find a channel" />
          </div>
          <button className="btn" style={{ flex: 'none' }} onClick={refresh} disabled={refreshing} aria-label="Refresh channel list"><RefreshCw size={16} className={refreshing ? 'spin' : ''} /></button>
        </div>
        {!pick && (
          <div className="row" style={{ marginBottom: 10 }}>
            <button className="btn sm" disabled={busy} onClick={() => (q ? toggle(shown.map((r) => r.channel_id), true) : toggle([], true, true))}>{q ? 'Turn shown ON' : 'Turn all ON'}</button>
            <button className="btn sm" disabled={busy} onClick={() => (q ? toggle(shown.map((r) => r.channel_id), false) : toggle([], false, true))}>{q ? 'Turn shown OFF' : 'Turn all OFF'}</button>
          </div>
        )}
        {rows.length === 0 ? <p className="muted center">No channels found yet. Tap the refresh button.</p> : (
          <div className="list">
            {shown.map((r) => pick ? (
              <button key={r.channel_id} className="item" disabled={!r.enabled} onClick={() => onPick(r)}>
                {r.is_group ? <Users size={18} color="var(--muted)" /> : <Megaphone size={18} color="var(--muted)" />}
                <div className="name">{r.title || 'Channel'}<small>{r.enabled ? (r.username ? `@${r.username}` : 'private') : 'turned off'}</small></div>
                <Check size={16} color="var(--muted)" />
              </button>
            ) : (
              <div className="item" key={r.channel_id}>
                {r.is_group ? <Users size={18} color="var(--muted)" /> : <Megaphone size={18} color="var(--muted)" />}
                <div className="name">{r.title || 'Channel'}<small>{r.username ? `@${r.username}` : 'private'}</small></div>
                <label className="switch"><input type="checkbox" checked={r.enabled} disabled={busy} onChange={(e) => toggle([r.channel_id], e.target.checked)} aria-label={`Search ${r.title}`} /><i /></label>
              </div>
            ))}
          </div>
        )}
        {!pick && <p className="muted" style={{ marginBottom: 0 }}>Channels that are OFF are left out of every search.</p>}
      </>)}
    </Sheet>
  );
}
