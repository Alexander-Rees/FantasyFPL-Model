import React, { useEffect, useState } from 'react';
import { auth, apiOrigin } from './hostedClient';
import './hosted.css';

function Squad({ token }) {
  const [state, setState] = useState('loading');
  useEffect(() => {
    if (state !== 'loading') return;
    let active = true;
    const controller = new AbortController();
    const deadline = setTimeout(() => {
      controller.abort();
      setState('The server is taking longer than 90 seconds to wake up.');
    }, 90000);
    let retry;
    async function read(delay) {
      try {
        const response = await fetch(apiOrigin + '/api/v1/me/squad', {
          headers: { Authorization: 'Bearer ' + token },
          signal: controller.signal, cache: 'no-store', redirect: 'error'
        });
        if (!active || controller.signal.aborted) return;
        if (response.ok) {
          const { players } = await response.json();
          if (active && !controller.signal.aborted) {
            setState(Array.isArray(players) ? players : 'Unexpected squad response.');
          }
          return;
        }
        if (response.status === 401) return setState('Session expired. Sign out and sign in again.');
        if (response.status === 403) return setState('This account is not linked to the saved squad.');
        if (response.status < 500) return setState('Squad unavailable.');
      } catch {
        // Only the read can be retried. Cancellation and logout stop the loop.
      }
      if (active && !controller.signal.aborted) {
        retry = setTimeout(() => read(Math.min(delay * 2, 12000)), delay);
      }
    }
    read(2000);
    return () => {
      active = false;
      clearTimeout(deadline);
      clearTimeout(retry);
      controller.abort();
    };
  }, [state, token]);

  if (state === 'loading') return <><p role="status">Waking the server and loading your picks…</p>
    <button onClick={() => setState('Loading cancelled.')}>Cancel</button></>;
  if (!Array.isArray(state)) return <><p role="alert">{state}</p>
    <button onClick={() => setState('loading')}>Retry</button></>;
  return <><p>{state.length ? state.length + ' saved picks' : 'No saved picks yet.'} · Read only</p>
    <ul>{state.map(p => <li key={p.id}><strong>{p.name}</strong><span>{p.team} · {p.position}</span></li>)}</ul></>;
}

export default function HostedApp() {
  const [session, setSession] = useState(undefined);
  const [recovery, setRecovery] = useState(location.pathname === '/auth/recovery');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [logoutFailed, setLogoutFailed] = useState(false);
  useEffect(() => {
    const { data } = auth.onAuthStateChange((event, next) => {
      if (event === 'PASSWORD_RECOVERY') setRecovery(true);
      if (event === 'SIGNED_OUT') setRecovery(false);
      if (next && location.pathname !== '/team') history.replaceState(null, '', '/team');
      setSession(next);
    });
    return () => data.subscription.unsubscribe();
  }, []);
  async function submit(event) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const email = form.get('email');
    const password = form.get('password');
    const reset = event.nativeEvent.submitter?.value === 'reset';
    if (reset && !email) return setMessage('Enter your email first.');
    setBusy(true);
    setMessage('');
    try {
      const { error } = reset ? await auth.resetPasswordForEmail(email, {
        redirectTo: location.origin + '/auth/recovery'
      }) : session ? await auth.updateUser({ password }) : await auth.signInWithPassword({ email, password });
      if (error) throw error;
      if (reset) setMessage('Check your email and open the recovery link in this browser.');
      else setRecovery(false);
    } catch {
      setMessage('Unable to complete that request. Check your details and connection.');
    } finally { setBusy(false); }
  }
  async function logout() {
    setLogoutFailed(false);
    setSession(null);
    setRecovery(false);
    setMessage('');
    try {
      const { error } = await auth.signOut({ scope: 'local' });
      if (error) throw error;
    } catch { setLogoutFailed(true); setMessage('Sign-out failed. Reconnect and retry before leaving this device.'); }
  }
  const updating = session && recovery;
  return <main className="hosted">
    <small>FANTASY FPL</small>
    <h1>{updating ? 'New password' : session ? 'My squad' : 'Owner sign-in'}</h1>
    {session === undefined ? <p>Checking session…</p> : session && !recovery
      ? <Squad key={session.user.id} token={session.access_token} />
      : <form onSubmit={submit}>
        {!session && <label>Email<input name="email" type="email" autoComplete="email" required /></label>}
        <label>Password<input name="password" type="password" autoComplete={updating ? 'new-password' : 'current-password'} required /></label>
        <button disabled={busy}>{updating ? 'Save password' : 'Sign in'}</button>
        {!session && <button value="reset" formNoValidate disabled={busy}>Reset password</button>}
      </form>}
    {message && <p role="status">{message}</p>}
    {(session || logoutFailed) && <button onClick={logout}>Sign out</button>}
  </main>;
}
