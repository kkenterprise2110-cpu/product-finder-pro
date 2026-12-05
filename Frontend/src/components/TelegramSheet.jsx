import { useEffect, useRef, useState } from 'react';
import QRCode from 'qrcode';
import { CheckCircle2, ExternalLink, KeyRound, Loader2, LogOut, QrCode, RefreshCw, Send, ShieldCheck, Smartphone } from 'lucide-react';
import Sheet from './Sheet.jsx';
import { api } from '../lib/api';
import ServerFix from './ServerFix.jsx';

export default function TelegramSheet({ status, onClose, onChanged }) {
  const connected = status?.status === 'CONNECTED';
  const [step, setStep] = useState(connected ? 'DONE' : 'QR');
  const [qr, setQr] = useState({ img: '', url: '' });
  const [qrTry, setQrTry] = useState(0);
  const alive = useRef(true);
  const [phone, setPhone] = useState('+91');
  const [otp, setOtp] = useState('');
  const [pw, setPw] = useState('');
  const [purge, setPurge] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [wrong, setWrong] = useState(false);
  useEffect(() => { api.wake(); return () => { alive.current = false; }; }, []);

  // QR login: show the code, then keep asking the server (long poll) until it was scanned
  useEffect(() => {
    if (step !== 'QR') return;
    const ctrl = new AbortController();
    let stop = false;
    (async () => {
      setErr(''); setWrong(false); setQr({ img: '', url: '' });
      try {
        let r = await api.qrStart();
        while (!stop) {
          const img = await QRCode.toDataURL(r.url, { margin: 1, width: 280, errorCorrectionLevel: 'M' });
          if (stop) return;
          setQr({ img, url: r.url });
          r = await api.qrCheck(ctrl.signal);
          if (r.status === 'NEED_2FA') { setStep('2FA'); return; }
          if (r.status === 'CONNECTED') { setStep('DONE'); onChanged(); return; }
        }
      } catch (x) {
        if (stop || x.status === -1) return;
        setErr(x.message); setWrong(x.code === 'WRONG_SERVER' || x.code === 'OFFLINE');
      }
    })();
    return () => { stop = true; ctrl.abort(); };
    // eslint-disable-next-line
  }, [step, qrTry]);

  const run = (fn) => async (e) => {
    e?.preventDefault();
    setBusy(true); setErr(''); setWrong(false);
    try { await fn(); } catch (x) { setErr(x.message); setWrong(x.code === 'WRONG_SERVER' || x.code === 'OFFLINE'); } finally { setBusy(false); }
  };
  const clean = () => phone.replace(/[\s-]/g, '');
  const sendOtp = run(async () => {
    if (!/^\+\d{8,15}$/.test(clean())) throw new Error('Enter your number with the country code, for example +919876543210.');
    await api.sendOtp(clean());
    setStep('OTP');
  });
  const verifyOtp = run(async () => {
    const r = await api.verifyOtp(otp.trim());
    if (r.status === 'NEED_2FA') return setStep('2FA');
    setStep('DONE'); onChanged();
  });
  const verify2fa = run(async () => { await api.verify2fa(pw); setPw(''); setStep('DONE'); onChanged(); });
  const disconnect = run(async () => { await api.disconnect(purge); onChanged(); onClose(); });

  return (
    <Sheet title="Telegram" subtitle="Secure and read-only" icon={<Send size={20} />} onClose={onClose}>
      {err && <div className="alert err" role="alert">{err}</div>}
      {wrong && <div style={{ marginBottom: 12 }}><ServerFix compact onFixed={() => { setErr(''); setWrong(false); }} /></div>}

      {step === 'QR' && (
        <div className="center">
          <p className="muted" style={{ marginTop: 0, textAlign: 'left' }}>
            No code is needed. On your phone open <b>Telegram &gt; Settings &gt; Devices &gt; Link Desktop Device</b> and scan this QR code.
          </p>
          <div className="qrbox">
            {qr.img ? <img src={qr.img} alt="Telegram login QR code" width="240" height="240" /> : <Loader2 className="spin" size={28} />}
          </div>
          {qr.url && (
            <a className="btn block" href={qr.url} style={{ marginTop: 12 }}><ExternalLink size={16} />Telegram is on this phone? Tap here</a>
          )}
          <div className="row" style={{ marginTop: 8 }}>
            <button type="button" className="btn ghost" onClick={() => setQrTry((n) => n + 1)}><RefreshCw size={15} />New QR</button>
            <button type="button" className="btn ghost" onClick={() => { setErr(''); setWrong(false); setStep('PHONE'); }}><Smartphone size={15} />Use a code instead</button>
          </div>
          <div className="note"><ShieldCheck size={16} />
            <span>The app only <b>reads</b> channel posts. It never sends, forwards or deletes anything. Your login is stored encrypted, and you can disconnect at any time.</span>
          </div>
        </div>
      )}

      {step === 'PHONE' && (
        <form onSubmit={sendOtp}>
          <p className="muted" style={{ marginTop: 0 }}>Enter the mobile number of your Telegram account, with the country code.</p>
          <div className="field"><Smartphone size={16} />
            <input className="input" type="tel" inputMode="tel" autoComplete="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+919876543210" required />
          </div>
          <button className="btn primary block" disabled={busy}>{busy && <Loader2 size={16} className="spin" />}Send code</button>
          <p className="muted" style={{ margin: '10px 0 0' }}>Telegram sometimes hides codes sent to apps (“violates Terms of Service”). If you see that, use the QR code.</p>
          <p className="center" style={{ margin: '6px 0 0' }}><button type="button" className="link" onClick={() => setStep('QR')}><QrCode size={14} style={{ verticalAlign: '-2px' }} /> Use QR code instead</button></p>
          <div className="note"><ShieldCheck size={16} />
            <span>The app only <b>reads</b> channel posts. It never sends, forwards or deletes anything. Your login is stored encrypted, and you can disconnect at any time.</span>
          </div>
        </form>
      )}

      {step === 'OTP' && (
        <form onSubmit={verifyOtp}>
          <p className="muted" style={{ marginTop: 0 }}>Enter the code Telegram just sent to your Telegram app for <b>{clean()}</b>.</p>
          <div className="field"><KeyRound size={16} />
            <input className="input" inputMode="numeric" autoComplete="one-time-code" value={otp} onChange={(e) => setOtp(e.target.value.replace(/\D/g, ''))} placeholder="12345" maxLength={8} required />
          </div>
          <button className="btn primary block" disabled={busy || otp.length < 4}>{busy && <Loader2 size={16} className="spin" />}Connect</button>
          <p className="center" style={{ margin: '10px 0 0' }}><button type="button" className="link" onClick={() => { setStep('QR'); setOtp(''); setErr(''); }}>Use QR code instead</button> · <button type="button" className="link" onClick={() => { setStep('PHONE'); setOtp(''); setErr(''); }}>Change number</button></p>
        </form>
      )}

      {step === '2FA' && (
        <form onSubmit={verify2fa}>
          <p className="muted" style={{ marginTop: 0 }}>Enter your Telegram 2-step verification password. It is not saved.</p>
          <div className="field"><ShieldCheck size={16} />
            <input className="input" type="password" autoComplete="off" value={pw} onChange={(e) => setPw(e.target.value)} placeholder="2-step password" required />
          </div>
          <button className="btn primary block" disabled={busy || !pw}>{busy && <Loader2 size={16} className="spin" />}Unlock and connect</button>
        </form>
      )}

      {step === 'DONE' && (
        <div className="center">
          <div className="success-ico"><CheckCircle2 size={34} /></div>
          <h3 style={{ margin: '0 0 4px' }}>Telegram is connected</h3>
          <p className="muted" style={{ margin: '0 0 16px' }}>
            {status?.phone ? <>Account {status.phone}. </> : null}All your channels are searched. Use <b>Channels</b> to turn some off.
          </p>
          <div className="row">
            <button className="btn primary" onClick={onClose}>Done</button>
            <button className="btn" onClick={() => setStep('DISCONNECT')}><LogOut size={16} />Disconnect</button>
          </div>
        </div>
      )}

      {step === 'DISCONNECT' && (
        <div>
          <p style={{ marginTop: 0 }}>Disconnect Telegram? This app will also be removed from <b>Telegram &gt; Settings &gt; Devices</b>.</p>
          <label className="check"><input type="checkbox" checked={purge} onChange={(e) => setPurge(e.target.checked)} />Also delete the saved photo index</label>
          <div className="row" style={{ marginTop: 10 }}>
            <button className="btn" onClick={() => setStep('DONE')} disabled={busy}>Cancel</button>
            <button className="btn danger" onClick={disconnect} disabled={busy}>{busy && <Loader2 size={16} className="spin" />}Disconnect</button>
          </div>
        </div>
      )}
    </Sheet>
  );
}
