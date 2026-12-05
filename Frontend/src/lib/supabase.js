import { createClient } from '@supabase/supabase-js';

const url = import.meta.env.VITE_SUPABASE_URL;
const anon = import.meta.env.VITE_SUPABASE_ANON_KEY;

export const configMissing = !url || !anon;

// The browser only uses Supabase for login. All data goes through the backend.
export const supabase = createClient(url || 'https://missing.supabase.co', anon || 'missing', {
  auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
});
