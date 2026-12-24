import React, { useEffect, useRef, useState } from 'react';
import { apiOrigin } from '../../hostedClient';
import PlayerTable from '../PlayerTable';

export default function FplPreview({ token, onSaved }) {
  const request = useRef(null);
  const [entry, setEntry] = useState('');
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => () => request.current?.abort(), []);

  async function preview(event) {
    event.preventDefault();
    if (busy) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setResult(null);
    setError('');
    const timeout = setTimeout(() => controller.abort(), 35000);
    try {
      const response = await fetch(apiOrigin + '/api/v1/me/squad/preview', {
        headers: { Authorization: 'Bearer ' + token, 'X-FPL-Entry-ID': entry },
        cache: 'no-store', redirect: 'error', signal: controller.signal
      });
      if (response.status === 401 || response.status === 403) {
        setError('Preview access denied. Sign in again.');
        return;
      }
      const data = await response.json();
      if (!response.ok) {
        setError(typeof data.message === 'string' ? data.message : 'Preview unavailable.');
        return;
      }
      if (!Number.isInteger(data.gameweek) || !Number.isFinite(data.bank) ||
          !Array.isArray(data.players) || data.players.length !== 15 ||
          !data.players.every((p, i) => p?.slot === i + 1 && typeof p.name === 'string' &&
            typeof p.position === 'string' && typeof p.team === 'string')) throw new Error();
      if (!controller.signal.aborted) setResult({ ...data,
        confirmation: response.headers?.get('X-Squad-Confirmation') });
    } catch {
      setError('Could not load the preview. Your saved squad is unchanged.');
    } finally {
      clearTimeout(timeout);
      setBusy(false);
    }
  }

  async function save() {
    if (busy || !result?.confirmation) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError('');
    const timeout = setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(apiOrigin + '/api/v1/me/squad/sync', {
        method: 'POST', cache: 'no-store', redirect: 'error', signal: controller.signal,
        headers: { Authorization: 'Bearer ' + token, 'X-Squad-Confirmation': result.confirmation }
      });
      if (response.status === 204) {
        onSaved(result.gameweek);
        return;
      }
      if (response.status === 409) {
        setError((await response.json()).message);
      } else throw new Error();
    } catch {
      setError('Save could not be confirmed. Reload your saved squad before trying again.');
    } finally {
      clearTimeout(timeout);
      setResult(null);
      setBusy(false);
    }
  }

  return <section className="fpl-preview">
    <h3>FPL gameweek preview</h3>
    <p>Check published picks before importing. Transfers after the deadline may be missing. Previewing leaves your saved squad unchanged.</p>
    <form onSubmit={preview}>
      <label>FPL entry ID <input required inputMode="numeric" pattern="[1-9][0-9]{0,9}"
        value={entry} disabled={busy} onChange={e => {
          setEntry(e.target.value); setResult(null); setError('');
        }} /></label>
      <button className="optimize-btn" disabled={busy}>{busy ? 'Loading…' : 'Preview picks'}</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {result && <>
      <h4>Gameweek {result.gameweek} · £{result.bank.toFixed(1)}m in the bank</h4>
      {result.chip && <p>Active chip · {result.chip}</p>}
      <h4>Starting XI</h4>
      <PlayerTable readOnly players={result.players.slice(0, 11).map(p => ({
        ...p, name: p.name + (p.captain ? ' (C)' : p.viceCaptain ? ' (VC)' : '')
      }))} />
      <h4>Bench in order</h4>
      <PlayerTable readOnly players={result.players.slice(11)} />
      {result.confirmation && <div>
        <p>Saving replaces all 15 picks in this app. Your official FPL team stays unchanged.</p>
        <button type="button" className="optimize-btn" disabled={busy} onClick={save}>
          {busy ? 'Saving…' : 'Replace saved squad with these 15 picks'}
        </button>
      </div>}
    </>}
  </section>;
}
