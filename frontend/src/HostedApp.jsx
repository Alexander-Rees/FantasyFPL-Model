import './hosted.css';
import LiveMarket from './components/hosted/LiveMarket';
import React, { useCallback, useEffect, useState, useRef } from 'react';
import { auth, apiOrigin } from './hostedClient';
import { BrowserRouter, Routes, Route, Navigate, Link, useNavigate, useSearchParams } from 'react-router-dom';
import NewsUnavailable from './components/hosted/NewsUnavailable';
import RAGChatUnavailable from './components/hosted/RAGChatUnavailable';
import Login from './components/Login';
import Dashboard from './components/Dashboard';
import FplPreview from './components/hosted/FplPreview';
import HostedOptimizer from './components/hosted/HostedOptimizer';
import PlayerTable from './components/PlayerTable';
import './components/TeamManagement.css';
import './components/Login.css';

export function Squad({ token, onLoaded, onOptimize }) {
  const [canOptimize, setCanOptimize] = useState(false);
  const report = useRef(onLoaded);
  report.current = onLoaded;
  const [savedWeek, setSavedWeek] = useState(null);
  const [previewEnabled, setPreviewEnabled] = useState(false);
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
          const { players, previewEnabled: available, optimizationEnabled } = await response.json();
          if (active && !controller.signal.aborted) {
            const valid = Array.isArray(players) && players.every(player => player &&
              Number.isSafeInteger(player.id) && typeof player.name === 'string' &&
              ['string', 'undefined'].includes(typeof player.position) &&
              ['string', 'undefined'].includes(typeof player.team)) &&
              new Set(players.map(player => player.id)).size === players.length;
            setPreviewEnabled(available === true);
            setCanOptimize(valid && optimizationEnabled === true && players.length === 15);
            if (valid) report.current?.(optimizationEnabled === true);
            setState(valid ? players : 'Unexpected squad response.');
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
  return <>
    {savedWeek && <p role="status">Saved Gameweek {savedWeek} picks.</p>}
    {previewEnabled && <FplPreview token={token} onSaved={week => {
      setSavedWeek(week);
      setState('loading');
    }} />}
    <div className="team-header-section"><h3>Saved squad</h3>
      {canOptimize && <button className="optimize-btn" onClick={onOptimize}>Optimize Team</button>}</div>
    <p>{state.length ? state.length + ' saved picks' : 'No saved picks yet.'}</p>
    <p>This saved list may be out of date. Reloading it does not fetch FPL picks.</p>
    <PlayerTable players={state} readOnly />
    <button className="optimize-btn" onClick={() => setState('loading')}>Reload saved squad</button></>;

}

// Tabs stay mounted, so a running optimization survives switching between them.
function Team({ token }) {
  const [params, setParams] = useSearchParams();
  const view = params.get('view');
  const tab = ['optimal', 'optimized'].includes(view) ? view : 'myTeam';
  const setTab = value => setParams(value === 'myTeam' ? {} : { view: value });
  const [optimization, setOptimization] = useState({ enabled: false, squadVersion: 0 });
  const [start, setStart] = useState(0);
  const { enabled, squadVersion } = optimization;
  const loaded = useCallback(available =>
    setOptimization(old => ({ enabled: available, squadVersion: old.squadVersion + 1 })), []);
  const tabClass = name => `tab${tab === name ? ' active' : ''}`;
  return <div className="team-content"><div className="tabs-container">
    <div className="tabs">
      <button className={tabClass('myTeam')} onClick={() => setTab('myTeam')}>My Team</button>
      <button className={tabClass('optimal')} disabled={!enabled} onClick={() => setTab('optimal')}>Optimal Team</button>
      <button className={tabClass('optimized')} disabled={!enabled} onClick={() => setTab('optimized')}>
        Optimized Predictions{!enabled && ' · Unavailable'}</button>
    </div>
    <section className="tab-content" hidden={enabled && tab !== 'myTeam'}>
      <LiveMarket token={token} />
      <LiveMarket token={token} performance />
      <Squad token={token} onLoaded={loaded} onOptimize={() => { setTab('optimized'); setStart(count => count + 1); }} />
      <p>{enabled ? 'AI advice is' : 'Optimization and AI advice are'} not available in this hosted release.</p>
    </section>
    {enabled && <section className="tab-content" hidden={tab === 'myTeam'}>
      <HostedOptimizer token={token} squadVersion={squadVersion} start={start} optimal={tab === 'optimal'} />
    </section>}
  </div></div>;
}

function HostedRoutes() {
  const navigate = useNavigate();
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const [session, setSession] = useState(undefined);
  const [recovery, setRecovery] = useState(location.pathname === '/auth/recovery');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [logoutFailed, setLogoutFailed] = useState(false);
  const signedOutLocally = useRef(false);
  useEffect(() => {
    const { data } = auth.onAuthStateChange((event, next) => {
      if (event === 'PASSWORD_RECOVERY') { setRecovery(true); setMessage(''); }
      if (event === 'SIGNED_OUT') setRecovery(false);
      if (event === 'PASSWORD_RECOVERY') navigateRef.current('/auth/recovery', { replace: true });

      setSession(signedOutLocally.current ? null : next);
    });
    return () => data.subscription.unsubscribe();
  }, []);
  async function submit({ email, password }, reset = false) {
    if (reset && !email) return setMessage('Enter your email first.');
    setBusy(true);
    setMessage('');
    if (!reset && !session) signedOutLocally.current = false;
    try {
      const { error } = reset ? await auth.resetPasswordForEmail(email, {
        redirectTo: location.origin + '/auth/recovery'
      }) : session ? await auth.updateUser({ password }) : await auth.signInWithPassword({ email, password });
      if (error) throw error;
      if (reset) setMessage('Check your email and open the recovery link in this browser.');
      else { setRecovery(false); navigate('/team', { replace: true }); }
    } catch {
      setMessage('Unable to complete that request. Check your details and connection.');
      if (!reset) throw new Error('Authentication failed');
    } finally { setBusy(false); }
  }
  async function logout() {
    signedOutLocally.current = true;
    setLogoutFailed(false);
    setSession(null);
    setRecovery(false);
    setMessage('');
    try {
      const { error } = await auth.signOut({ scope: 'local' });
      if (error) throw error;
    } catch { setLogoutFailed(true); setMessage('Sign-out failed. Reconnect and retry before leaving this device.'); }
  }
  const updating = Boolean(session && recovery);
  const login = <Login hostedAuth={{ updating, busy, message,
    signIn: fields => submit(fields), reset: email => submit({ email }, true) }} />;
  const signOut = <button className="logout-btn" onClick={logout}>Sign out</button>;
  const squad = session ? <div className="team-management">
    <header className="team-header"><div className="user-info"><h2>My squad</h2></div>
      <Link className="logout-btn" to="/dashboard">Dashboard</Link>
      <Link className="logout-btn" to="/news">FPL News</Link>{signOut}</header>
    <Team key={session.user.id} token={session.access_token} /></div> : <Navigate to="/login" replace />;
  if (session === undefined) return <div className="login-container"><p role="status">Checking session…</p></div>;
  if (logoutFailed) return <div className="login-container"><div className="login-form" role="alert">
    <p>{message}</p><button className="login-btn" onClick={logout}>Sign out</button>
  </div></div>;
  if (recovery) return <>{login}{session && <div className="team-header">{signOut}</div>}</>;
  return <>
    <Routes>
      <Route path="/login" element={session ? <Navigate to="/team" replace /> : login} />
      <Route path="/auth/recovery" element={login} />
      <Route path="/team" element={squad} />
      <Route path="/" element={<Dashboard hostedSession={session} signOut={signOut} />} />
      <Route path="/dashboard" element={session ? <Dashboard hostedSession={session} signOut={signOut} /> : <Navigate to="/login" replace />} />
      {['/news', '/assistant'].map(path => <Route key={path} path={path} element={session
        ? <div className="team-management"><h2>{path === '/news' ? 'FPL News' : 'AI Assistant'}</h2>
          {path === '/news' ? <NewsUnavailable /> : <RAGChatUnavailable />}
          <div className="team-header"><Link className="logout-btn" to="/team">My Team</Link>{signOut}</div></div>
        : <Navigate to="/login" replace />} />)}
      <Route path="*" element={<Navigate to="/login" replace />} />
    </Routes>

  </>;
}

export default function HostedApp() {
  return <BrowserRouter><HostedRoutes /></BrowserRouter>;
}
