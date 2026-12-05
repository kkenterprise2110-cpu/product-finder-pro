import { useCallback, useEffect, useState } from 'react';

// Lets the person add the app to the phone's home screen.
export default function useInstall() {
  const [evt, setEvt] = useState(null);
  const [installed, setInstalled] = useState(false);
  const standalone = typeof window !== 'undefined' &&
    (window.matchMedia?.('(display-mode: standalone)').matches || window.navigator.standalone === true);
  const ios = typeof navigator !== 'undefined' && /iphone|ipad|ipod/i.test(navigator.userAgent);

  useEffect(() => {
    const onPrompt = (e) => { e.preventDefault(); setEvt(e); };
    const onInstalled = () => { setInstalled(true); setEvt(null); };
    window.addEventListener('beforeinstallprompt', onPrompt);
    window.addEventListener('appinstalled', onInstalled);
    return () => { window.removeEventListener('beforeinstallprompt', onPrompt); window.removeEventListener('appinstalled', onInstalled); };
  }, []);

  const install = useCallback(async () => {
    if (!evt) return false;
    evt.prompt();
    const r = await evt.userChoice;
    setEvt(null);
    return r.outcome === 'accepted';
  }, [evt]);

  return { canPrompt: !!evt, install, ios, standalone: standalone || installed };
}
