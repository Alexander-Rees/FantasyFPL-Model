import OptimalPitch from './OptimalPitch';
import Affordability from './Affordability';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { apiOrigin } from '../../hostedClient';
import OptimizationResults from '../OptimizationResults';

const PATH = apiOrigin + '/api/v1/me/optimizations';
const FORMATIONS = ['3-4-3', '3-5-2', '4-3-3', '4-4-2', '4-5-1', '5-2-3', '5-3-2', '5-4-1'];
const WAIT = 120000;
const STALE = ['SQUAD_CHANGED', 'PREDICTIONS_CHANGED', 'GAMEWEEK_CHANGED', 'SEASON_MISMATCH', 'PREDICTIONS_UNAVAILABLE'];
const unfinished = job => ['queued', 'running'].includes(job?.status);
const newKey = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');

class RequestError extends Error {
  constructor(message, status, code) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

// Every request has its own limit and also stops with the screen that started it.
async function call(path, token, signal, limit, options = {}) {
  const controller = new AbortController();
  const stop = () => controller.abort();
  const timer = setTimeout(stop, limit);
  signal.addEventListener('abort', stop, { once: true });
  if (signal.aborted) stop();
  try {
    const response = await fetch(path, { cache: 'no-store', redirect: 'error', ...options, signal: controller.signal,
      headers: { Authorization: 'Bearer ' + token, ...options.headers } });
    if (response.status === 401) throw new RequestError('Session expired. Sign out and sign in again.', 401);
    if (response.status === 403) throw new RequestError('This account is not linked to the saved squad.', 403);
    let body = null;
    try { body = await response.json(); } catch { /* A gateway page is reported by its status below. */ }
    if (!response.ok) {
      throw new RequestError(typeof body?.message === 'string' ? body.message : 'Optimization is unavailable right now.',
        response.status, body?.code);
    }
    return body;
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', stop);
  }
}

const isPlayer = p => Number.isSafeInteger(p?.id) && ['name', 'position', 'team'].every(k => typeof p[k] === 'string') &&
  Number.isFinite(p.predictedPoints) && (p.priceTenths === null || Number.isInteger(p.priceTenths));

function checkedJob(job) {
  const result = job?.result;
  const valid = typeof job?.jobId === 'string' && typeof job.status === 'string' && (job.status !== 'completed' || (
    Array.isArray(result?.startingXi) && result.startingXi.length === 11 && Array.isArray(result.bench) &&
    result.bench.length === 4 && [...result.startingXi, ...result.bench].every(isPlayer) &&
    Array.isArray(result.transfers) && result.transfers.every(t => isPlayer(t?.out) && isPlayer(t?.in) &&
      Number.isInteger(t.costTenths)) && Number.isFinite(result.predictedPoints) && result.comparison &&
    [result.captainId, result.viceCaptainId].every(id => result.startingXi.some(p => p.id === id))));
  if (!valid) throw new RequestError('Unexpected optimization response.', 200);
  return job;
}

const when = value => new Date(value).toLocaleString();
const money = tenths => `£${(tenths / 10).toFixed(1)}M`;

function Freshness({ season, version, gameweek, publishedAt, deadline, current = false }) {
  const [now, setNow] = useState(Date.now);
  const published = Date.parse(publishedAt);
  const due = Date.parse(deadline);
  const known = gameweek && Number.isFinite(published) && published <= now;
  const expires = Math.min(published + 86400000, Number.isFinite(due) ? due : Infinity);
  useEffect(() => {
    if (!current || !known || expires <= now) return;
    const timer = setTimeout(() => setNow(Date.now()), Math.max(0, expires - Date.now()));
    return () => clearTimeout(timer);
  }, [current, known, expires, now]);
  const utc = stamp => new Date(stamp).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  return <>
    <p>{current ? 'Current predictions' : 'Result snapshot'} · {season} · release{' '}
      <span title={version}>{version?.length > 16 ? version.slice(0, 12) : version || 'unknown'}</span> ·{' '}
      {gameweek ? `Gameweek ${gameweek}` : 'gameweek not recorded'} ·{' '}
      {known ? `published ${utc(published)}` : 'publish time not recorded'}</p>
    {current && (!known ? <p>Prediction freshness is unknown.</p>
      : now >= expires ? <p className="optimization-error" role="status">
        {now >= due ? 'The forecast deadline has passed.' : 'Predictions are at least 24 hours old.'}
        {' '}Check the latest team news before using these results.</p>
      : Number.isFinite(due) ? <p>Forecast deadline {utc(due)}</p> : <p>Forecast deadline unknown.</p>)}
  </>;
}

function Result({ job, outdated, live, reload, busy }) {
  const { result } = job;
  const { currentLineupPoints: current, currentSquadBestPoints: best } = result.comparison;
  const baseline = current ?? (result.mode === 'LINEUP' ? null : best);
  const change = baseline === null ? null : result.predictedPoints - baseline;
  const row = p => ({ ...p, value: p.priceTenths === null ? null : p.priceTenths / 10 });
  const marked = p => ({ ...row(p),
    name: p.name + (p.id === result.captainId ? ' (C)' : p.id === result.viceCaptainId ? ' (VC)' : '') });
  const byId = id => row(result.startingXi.find(p => p.id === id));
  const summary = [
    ['Predicted Points:', `${result.predictedPoints.toFixed(1)} pts`],
    ...(current === null ? [] : [['Current Lineup:', `${current.toFixed(1)} pts`]]),
    ...(best === null || result.mode === 'LINEUP' ? [] : [['Best Without Transfers:', `${best.toFixed(1)} pts`]]),
    ...(change === null ? [] : [['Change:', `${change > 0 ? '+' : ''}${change.toFixed(1)} pts`]]),
    ['Formation:', result.formation],
    ...(result.budget ? [['Squad Value:', money(result.budget.squadValueTenths)],
      ['Money Left:', money(result.budget.remainingTenths)]] : []),
  ];
  return <OptimizationResults exact summary={summary} result={{
    formation: result.formation, captain: byId(result.captainId), viceCaptain: byId(result.viceCaptainId),
    optimalTeam: result.startingXi.map(marked), bench: result.bench.map(row),
    transfers: result.transfers.map(t => ({ playerOut: row(t.out), playerIn: row(t.in), cost: t.costTenths / 10 })),
  }}>
    <div className="optimization-notes">
      {outdated && <p role="note"><strong>Your squad or the predictions have changed since this result. Optimize again.</strong></p>}
      <Freshness season={job.season} version={job.predictionVersion} gameweek={job.gameweek}
        publishedAt={job.predictionsPublishedAt} />
      <p>Optimized {when(job.finishedAt)}. Points count the captain twice. This is a suggestion only. Your saved
        squad and official FPL team stay unchanged.</p>
      {baseline === null && <p>Your current lineup is not saved here, so there is nothing to compare this with.</p>}
      {result.mode === 'TRANSFERS' && result.transfers.length === 0 && <p>No transfer improves this team enough to suggest it.</p>}
      {!outdated && (result.mode === 'NEW_SQUAD' || result.transfers.length > 0) &&
        <Affordability result={result} live={live} reload={reload} busy={busy} />}
      {result.budget?.saleValues && <p>Sales use listed prices. FPL may pay you less for players who have risen in price.</p>}
      <p>Check injury and availability news in My Team before the deadline.
        {result.data?.unusablePlayers > 0 && ` ${result.data.unusablePlayers} players without a price or prediction were left out.`}</p>
    </div>
  </OptimizationResults>;
}

// Mounted per signed-in user, so signing out or switching account drops all of this and stops polling.
export default function HostedOptimizer({ token, squadVersion, start, optimal }) {
  const screen = useRef(null);
  const latestToken = useRef(token);
  latestToken.current = token;
  const poll = useRef(null);
  const attempt = useRef(null);
  const [context, setContext] = useState(null);
  const [job, setJob] = useState(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [paused, setPaused] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [loading, setLoading] = useState(true);
  const revision = useRef(null);
  const [settings, setSettings] = useState(null);

  // Follow one job for up to two minutes. The job itself carries on, so this can always resume.
  const follow = useCallback(async id => {
    poll.current?.abort();
    const controller = new AbortController();
    poll.current = controller;
    const { signal } = controller;
    const started = Date.now();
    let rejected = 0;
    setPaused(false);
    try {
      while (!signal.aborted) {
        const elapsed = Date.now() - started;
        if (elapsed >= WAIT) return setPaused(true);
        await new Promise(resolve => {
          const timer = setTimeout(resolve, elapsed < 10000 ? 1000 : elapsed < 30000 ? 2000 : 5000);
          signal.addEventListener('abort', () => { clearTimeout(timer); resolve(); }, { once: true });
        });
        if (signal.aborted) return;
        try {
          const next = checkedJob(await call(`${PATH}/${encodeURIComponent(id)}`, latestToken.current, signal, 15000));
          if (signal.aborted) return;
          rejected = 0;
          setNotice('');
          setJob(next);
          if (!unfinished(next)) return;
        } catch (problem) {
          if (signal.aborted) return;
          // A device that just woke may poll before its session is renewed.
          if (problem.status === 401) {
            rejected ||= Date.now();
            if (Date.now() - rejected < 15000) {
              setNotice('Renewing your session…');
              continue;
            }
          }
          if (problem.status && problem.status < 500) {
            setJob(null);
            setNotice('');
            return setError(problem.message);
          }
          // The server may be restarting. The job is stored, so keep asking.
          setNotice('Reconnecting to the server…');
        }
      }
    } finally {
      if (poll.current === controller) poll.current = null;
    }
  }, []);

  const load = useCallback(async signal => {
    setLoading(true);
    setPaused(false);
    setNotice('');
    try {
      const next = await call(PATH, latestToken.current, signal, 30000);
      if (signal.aborted) return;
      if (!Number.isInteger(next?.squadRevision) || typeof next.season !== 'string') throw new Error();
      const latest = next.latestJob && checkedJob(next.latestJob);
      setContext(next);
      const bank = next.bankTenths === null ? '' : (next.bankTenths / 10).toFixed(1);
      // Another squad has another bank. Keep the owner's own entry only for the squad it was typed for.
      const changed = revision.current !== next.squadRevision;
      revision.current = next.squadRevision;
      setSettings(existing => existing ? { ...existing, ...(changed && { bank }) } : {
        mode: next.bankTenths === null ? 'LINEUP' : 'TRANSFERS', formation: 'AUTO', maxTransfers: '1', bank, budget: '100.0',
      });
      setJob(latest || null);
      if (unfinished(latest)) follow(latest.jobId);
    } catch (problem) {
      if (!signal.aborted) setError(problem.status ? problem.message : 'Could not load optimization. Check your connection.');
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  }, [follow]);

  useEffect(() => {
    const controller = new AbortController();
    screen.current = controller;
    // The previous request was abandoned. If the server accepted it, it comes back as the latest job.
    setSubmitting(false);
    load(controller.signal);
    return () => {
      controller.abort();
      poll.current?.abort();
    };
  }, [load, squadVersion]);

  const busy = loading || submitting || (unfinished(job) && !paused);

  async function submit(benchmark = optimal) {
    if (busy || !context || !settings) return;
    const tenths = text => /^\d{1,3}(\.\d)?$/.test(text.trim()) ? Math.round(parseFloat(text) * 10) : null;
    const { mode, formation } = benchmark ? { mode: 'NEW_SQUAD', formation: 'AUTO' } : settings;
    const body = { mode, formation, season: context.season, gameweek: context.gameweek,
      predictionVersion: context.predictionVersion, squadRevision: context.squadRevision };
    if (mode === 'TRANSFERS') {
      body.maxTransfers = /^\d{1,2}$/.test(settings.maxTransfers) ? Number(settings.maxTransfers) : null;
      body.bankTenths = tenths(settings.bank);
      if (body.maxTransfers === null || body.maxTransfers > 15) return setError('Enter 0 to 15 free transfers.');
      if (body.bankTenths === null || body.bankTenths > 2000) return setError('Enter your bank balance, for example 1.5.');
    }
    if (mode === 'NEW_SQUAD') {
      body.budgetTenths = benchmark ? 1000 : tenths(settings.budget);
      if (!body.budgetTenths || body.budgetTenths > 2000) return setError('Enter a budget, for example 100.0.');
    }
    const payload = JSON.stringify(body);
    // After an unconfirmed attempt, reuse its key so the server cannot start the same work twice.
    if (attempt.current?.payload !== payload) attempt.current = { payload, key: newKey() };
    const { signal } = screen.current;
    poll.current?.abort();
    setSubmitting(true);
    setPaused(false);
    setError('');
    setNotice('');
    setJob(null);
    try {
      const next = checkedJob(await call(PATH, latestToken.current, signal, 90000, { method: 'POST', body: payload,
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': attempt.current.key } }));
      if (signal.aborted) return;
      attempt.current = null;
      setJob(next);
      if (unfinished(next)) follow(next.jobId);
    } catch (problem) {
      if (signal.aborted) return;
      if (problem.status && problem.status < 500) attempt.current = null;
      setError(problem.status ? problem.message : 'The server did not confirm the request. Retry to continue it safely.');
      if (STALE.includes(problem.code)) load(signal);
    } finally {
      if (!signal.aborted) setSubmitting(false);
    }
  }

  async function cancel() {
    const { signal } = screen.current;
    const id = job.jobId;
    poll.current?.abort();
    setNotice('Cancelling…');
    try {
      const next = checkedJob(await call(`${PATH}/${encodeURIComponent(id)}/cancel`, latestToken.current, signal, 15000,
        { method: 'POST' }));
      if (signal.aborted) return;
      setNotice('');
      setJob(next);
    } catch (problem) {
      if (signal.aborted) return;
      setNotice('');
      setError('Could not confirm the cancellation. ' + (problem.status ? problem.message : 'Check your connection.'));
      follow(id);
    }
  }

  // The My Team button starts a run here with the current settings.
  const submitRef = useRef(submit);
  submitRef.current = submit;
  const handled = useRef(start);
  const ready = Boolean(context && settings && !loading);
  useEffect(() => {
    if (ready && start > handled.current) {
      handled.current = start;
      submitRef.current();
    }
  }, [start, ready]);

  // Never reuse a custom formation or an optimization from a different release.
  const matches = job?.status === 'completed' && job.result.mode === 'NEW_SQUAD' &&
    job.request?.formation === 'AUTO' && !job.request.lockedPlayerIds?.length &&
    !job.request.excludedPlayerIds?.length && job.result.budget?.limitTenths === 1000 &&
    job.season === context?.season && job.gameweek === context?.gameweek &&
    job.squadRevision === context?.squadRevision && job.predictionVersion === context?.predictionVersion;
  const opened = useRef(false);
  useEffect(() => {
    if (!optimal) { opened.current = false; return; }
    if (!ready || busy || unfinished(job) || opened.current || error || !context.predictionVersion || !context.gameweek) return;
    opened.current = true;
    if (!matches) submitRef.current(true);
  }, [optimal, ready, busy, job, matches, error, context]);

  function reload() {
    setError('');
    load(screen.current.signal);
  }

  if (!context) return <div className="optimization-settings">
    {error ? <><p role="alert" className="optimization-error">{error}</p>
      <button className="optimize-btn" onClick={reload}>Retry</button></>
      : <p role="status">Loading optimization…</p>}
  </div>;

  const field = name => ({ id: name, value: settings[name], disabled: busy,
    onChange: event => { const { value } = event.target; setError(''); setSettings(old => ({ ...old, [name]: value })); } });
  const outdated = job?.status === 'completed' && (job.squadRevision !== context.squadRevision ||
    job.predictionVersion !== context.predictionVersion || job.gameweek !== context.gameweek);
  const failed = job && !unfinished(job) && job.status !== 'completed';
  const status = submitting ? 'Submitting request…' : notice || (unfinished(job) && !paused &&
    (job.status === 'queued' ? 'Queued for optimization…' : 'Calculating your lineup…'));
  return <>
    <div className="optimization-settings">
      {optimal ? <>
        <h3>Optimal Team</h3>
        <p>Random Forest · £100m squad · Best formation</p>
        <p>Built from scratch using published prices. Your saved squad stays unchanged.</p>
        {context.predictionVersion && !context.gameweek && <p>Waiting for a forecast with a confirmed gameweek.</p>}
        {unfinished(job) && <button className="optimize-btn cancel-btn" onClick={cancel}>Cancel</button>}
      </> : <>
      <h3>Optimization Settings</h3>
      <form onSubmit={event => { event.preventDefault(); submit(); }} noValidate>
        <div className="settings-grid">
          <div className="setting-group"><label htmlFor="mode">Goal:</label>
            <select {...field('mode')}>
              <option value="LINEUP">Best lineup from my squad</option>
              <option value="TRANSFERS">Suggest transfers</option>
              <option value="NEW_SQUAD">Build a new squad</option>
            </select></div>
          <div className="setting-group"><label htmlFor="formation">Formation:</label>
            <select {...field('formation')}>
              <option value="AUTO">Best available</option>
              {FORMATIONS.map(shape => <option key={shape} value={shape}>{shape}</option>)}
            </select></div>
          {settings.mode === 'TRANSFERS' && <>
            <div className="setting-group"><label htmlFor="maxTransfers">Free Transfers:</label>
              <input type="number" inputMode="numeric" min="0" max="15" {...field('maxTransfers')} /></div>
            <div className="setting-group"><label htmlFor="bank">In the Bank (M):</label>
              <input type="number" inputMode="decimal" min="0" max="200" step="0.1" {...field('bank')} />
              {context.bankTenths === null && <small>Not saved with this squad. Enter it from FPL.</small>}</div>
          </>}
          {settings.mode === 'NEW_SQUAD' && <div className="setting-group"><label htmlFor="budget">Budget (M):</label>
            <input type="number" inputMode="decimal" min="0" max="200" step="0.1" {...field('budget')} /></div>}
        </div>
        <button className="optimize-btn" disabled={busy}>{loading ? 'Loading...' : busy ? 'Optimizing...' : 'Optimize Team'}</button>
        {unfinished(job) && !submitting && <button type="button" className="optimize-btn cancel-btn" onClick={cancel}
          disabled={notice === 'Cancelling…'}>Cancel</button>}
      </form></>}
      {context.predictionVersion ? <Freshness key={context.predictionVersion} current season={context.season} version={context.predictionVersion}
        gameweek={context.gameweek} publishedAt={context.publishedAt} deadline={context.forecastDeadline} />
        : <p>No complete set of predictions is available yet.</p>}
    </div>
    {status && <p role="status" className="optimization-status">{status}</p>}
    {paused && unfinished(job) && <div className="optimization-status"><p role="status">Still working after two minutes. The request is saved,
      so you can check again or come back later.</p>
      <button className="optimize-btn" onClick={() => follow(job.jobId)}>Check again</button></div>}
    {error && <div role="alert" className="optimization-error">{error}{' '}
      {optimal && !attempt.current && <button className="optimize-btn" onClick={reload}>Reload forecast</button>}
      {attempt.current && <button className="optimize-btn" onClick={() => submit()}>Retry</button>}</div>}
    {failed && !error && <div role="alert" className="optimization-error">{job.message || 'Optimization failed.'}{' '}
      <button className="optimize-btn" onClick={() => submit()}>Try again</button></div>}
    {optimal && matches && <OptimalPitch key={job.jobId} result={job.result} live={context.livePrices} busy={busy} reload={reload} />}
    {!optimal && job?.status === 'completed' && <Result job={job} outdated={outdated} live={context.livePrices} reload={reload} busy={busy} />}
  </>;
}
