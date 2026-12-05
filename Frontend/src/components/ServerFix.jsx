import { useEffect, useState } from 'react';
import { CheckCircle2, Loader2, Server } from 'lucide-react';
import { api, defaultBase, getBase, setBase } from '../lib/api';

// Shows which server the app talks to, checks it, and lets the person correct it without rebuilding.
export default function ServerFix({ onFixed, compact = false }) {
  const [url, setUrl] = useState(getBase());
  const [state, setState] = useState({ busy: true, ok: false, msg: '' });

  const check = async () => {
    setState({ busy: true, ok: false, msg: '' });
    const r = await api.ping();
    setState({ busy: false, ok: r.ok, msg: r.ok ? 'Server is working.' : r.reason });
    return r.ok;
  };
  useEffect(() => { check(); /* eslint-disable-next-line */ }, []);

  const save = async (e) => {
    e?.preventDefault();
    let u = url.trim();
    if (u && !/^https?:\/\//i.test(u)) u = `https://${u}`;
    setBase(u === defaultBase() ? '' : u);
    setUrl(getBase());
    if (await check()) onFixed?.();
  };

  return (
    <form onSubmit={save} className={compact ? 'serverfix compact' : 'serverfix'}>
      <label className="label" style={{ marginTop: 0 }}>Server address (Render backend)</label>
      <div className="field"><Server size={16} />
        <input className="input" inputMode="url" autoCapitalize="none" autoCorrect="off" spellCheck="false" value={url}
          onChange={(e) => setUrl(e.target.value)} placeholder="https://your-app.onrender.com" />
      </div>
      {state.msg && (
        <div className={`alert ${state.ok ? 'ok' : 'err'}`} role="status">
          {state.ok && <CheckCircle2 size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />}{state.msg}
        </div>
      )}
      <button className="btn block" disabled={state.busy}>{state.busy && <Loader2 size={16} className="spin" />}Save and test</button>
    </form>
  );
}
