import { CircleUserRound, Download, LogOut, Send, Smartphone } from 'lucide-react';
import Sheet from './Sheet.jsx';
import ServerFix from './ServerFix.jsx';

export default function AccountSheet({ email, status, install, onTelegram, onLogout, onClose, toast }) {
  const idx = status?.index;
  const pct = idx && idx.total ? Math.round((idx.done / idx.total) * 100) : 0;
  const doInstall = async () => {
    if (install.canPrompt) { const ok = await install.install(); if (ok) toast('App installed.'); }
  };
  return (
    <Sheet title="Account" subtitle={email} icon={<CircleUserRound size={20} />} onClose={onClose}>
      <button className="item" onClick={onTelegram} style={{ marginBottom: 10 }}>
        <Send size={18} color="var(--brand)" />
        <div className="name">Telegram<small>{status?.status === 'CONNECTED' ? `Connected ${status.phone || ''}` : status?.status === 'EXPIRED' ? 'Session expired. Reconnect.' : 'Not connected'}</small></div>
      </button>

      {status?.status === 'CONNECTED' && idx && (
        <div className="item" style={{ display: 'block', marginBottom: 10 }}>
          <div className="name" style={{ whiteSpace: 'normal' }}>Photo search index
            <small>{idx.building ? `Building: ${idx.done} of ${idx.total} channels (${pct}%). Photo search already works for the finished channels.` : 'Ready. New posts are added automatically.'}</small>
          </div>
          {idx.building && <div className="progress"><i style={{ width: `${pct}%` }} /></div>}
        </div>
      )}

      {!install.standalone && (
        <div className="item" style={{ display: 'block', marginBottom: 10 }}>
          <div className="name" style={{ whiteSpace: 'normal', display: 'flex', alignItems: 'center', gap: 8 }}><Smartphone size={18} color="var(--brand)" />Add to home screen</div>
          {install.canPrompt ? (
            <button className="btn primary block" style={{ marginTop: 10 }} onClick={doInstall}><Download size={16} />Install app</button>
          ) : install.ios ? (
            <ol className="steps"><li>Tap the <b>Share</b> button in Safari.</li><li>Choose <b>Add to Home Screen</b>.</li><li>Tap <b>Add</b>.</li></ol>
          ) : (
            <ol className="steps"><li>Open the browser menu (three dots).</li><li>Tap <b>Install app</b> or <b>Add to Home screen</b>.</li><li>Confirm.</li></ol>
          )}
        </div>
      )}
      <details className="item" style={{ display: 'block', marginBottom: 10 }}>
        <summary className="name" style={{ cursor: 'pointer' }}>Server settings<small>Use this only if the app says it cannot reach the server</small></summary>
        <div style={{ marginTop: 10 }}><ServerFix onFixed={() => toast('Server saved.')} /></div>
      </details>
      <button className="btn block" onClick={onLogout}><LogOut size={16} />Log out</button>
    </Sheet>
  );
}
