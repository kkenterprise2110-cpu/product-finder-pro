import { useState } from 'react';
import { Eye, EyeOff, Loader2, Lock, Mail, Search, TriangleAlert } from 'lucide-react';
import { configMissing, supabase } from '../lib/supabase';

export default function AuthScreen() {
  const [mode, setMode] = useState('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [info, setInfo] = useState('');

  const go = (m) => { setMode(m); setErr(''); setInfo(''); };

  const submit = async (e) => {
    e.preventDefault();
    setErr(''); setInfo('');
    if (mode !== 'reset' && password.length < 8) return setErr('Password must have at least 8 characters.');
    setBusy(true);
    try {
      if (mode === 'login') {
        const { error } = await supabase.auth.signInWithPassword({ email: email.trim(), password });
        if (error) throw error;
      } else if (mode === 'signup') {
        const { data, error } = await supabase.auth.signUp({ email: email.trim(), password, options: { emailRedirectTo: location.origin } });
        if (error) throw error;
        if (!data.session) setInfo('Account created. We sent a confirmation link to your email. Open it, then log in.');
      } else {
        const { error } = await supabase.auth.resetPasswordForEmail(email.trim(), { redirectTo: location.origin });
        if (error) throw error;
        setInfo('Password reset link sent to your email.');
      }
    } catch (x) {
      const m = (x.message || '').toLowerCase();
      setErr(
        m.includes('invalid login') ? 'Wrong email or password.'
        : m.includes('already') ? 'An account with this email already exists. Please log in.'
        : m.includes('rate') ? 'Too many attempts. Please wait a moment and try again.'
        : m.includes('not confirmed') ? 'Please confirm your email first (check inbox and spam).'
        : x.message || 'Something went wrong.',
      );
    } finally { setBusy(false); }
  };

  return (
    <main className="auth-wrap">
      <form className="auth-card" onSubmit={submit}>
        <div className="brand"><span className="brand-mark"><Search size={18} color="#fff" /></span>Product Finder Pro</div>
        <p className="sub">Find any product, price and stock in your Telegram channels.</p>
        {configMissing && <div className="alert err"><TriangleAlert size={14} style={{ verticalAlign: -2 }} /> VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY are not set in Vercel.</div>}
        {mode !== 'reset' && (
          <div className="tabs" role="tablist">
            <button type="button" role="tab" aria-selected={mode === 'login'} onClick={() => go('login')}>Log in</button>
            <button type="button" role="tab" aria-selected={mode === 'signup'} onClick={() => go('signup')}>Sign up</button>
          </div>
        )}
        {err && <div className="alert err" role="alert">{err}</div>}
        {info && <div className="alert ok" role="status">{info}</div>}
        <label className="sr-only" htmlFor="email">Email</label>
        <div className="field"><Mail size={16} />
          <input id="email" className="input" type="email" autoComplete="email" placeholder="Email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        {mode !== 'reset' && (<>
          <label className="sr-only" htmlFor="pw">Password</label>
          <div className="field"><Lock size={16} />
            <input id="pw" className="input" type={show ? 'text' : 'password'} autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              placeholder="Password (8+ characters)" required minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} style={{ paddingRight: 48 }} />
            <button type="button" className="icon-btn" aria-label={show ? 'Hide password' : 'Show password'} onClick={() => setShow(!show)} style={{ position: 'absolute', right: 2, top: 2 }}>
              {show ? <EyeOff size={18} /> : <Eye size={18} />}
            </button>
          </div>
        </>)}
        <button className="btn primary block" style={{ minHeight: 48 }} disabled={busy || configMissing}>
          {busy && <Loader2 size={16} className="spin" />}
          {mode === 'login' ? 'Log in' : mode === 'signup' ? 'Create account' : 'Send reset link'}
        </button>
        <p className="center" style={{ margin: '12px 0 0' }}>
          {mode === 'reset'
            ? <button type="button" className="link" onClick={() => go('login')}>Back to log in</button>
            : mode === 'login' && <button type="button" className="link" onClick={() => go('reset')}>Forgot password?</button>}
        </p>
      </form>
    </main>
  );
}
