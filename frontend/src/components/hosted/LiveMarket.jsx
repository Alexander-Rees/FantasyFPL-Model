import Performance from './Performance';
import { MinutesStamp, Opponent, PlayerMinutes } from './FixtureOutlook';
import React, { useEffect, useState } from 'react';
import { apiOrigin } from '../../hostedClient';

const date = value => value ? new Date(value).toLocaleString() : 'TBC';
const money = value => '£' + (value / 10).toFixed(1) + 'm';

function Stamp({ title, feed, hours, now }) {
  return <p><strong>{title}</strong>{now - Date.parse(feed.checked) > hours * 3600000 && ' · Stale'}
    <br />Checked {date(feed.checked)} · Changed {date(feed.changed)}</p>;
}

export function MarketView({ snapshot: { market, fixtures, minutes } }) {
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(20);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60000);
    return () => clearInterval(timer);
  }, []);
  const players = market.players.filter(p =>
    (p.name + ' ' + market.teams[p.team]).toLowerCase().includes(query.trim().toLowerCase()));
  const rounds = fixtures.deadlines.map((deadline, i) => ({ deadline, week: i + 1 }))
    .filter(r => Date.parse(r.deadline) > now).slice(0, 6);
  const week = rounds[0]?.week;
  const stale = minutes?.status !== 'ok' || minutes.week !== week ||
    now - Date.parse(minutes.published) >= 86400000 || now - Date.parse(minutes.checked) >= 21600000;
  return <>
    <Stamp title="Market" feed={market} hours={2} now={now} />
    <Stamp title="Fixtures" feed={fixtures} hours={6} now={now} />
    <MinutesStamp feed={minutes} now={now} stale={stale} />
    <p>The optimizer uses prices from its published forecast. Check affordability in FPL.
      Price signals and projections are estimates, not probabilities.</p>
    {fixtures.difficulty && <p>FPL difficulty · 1 easy to 5 hard. Tap an opponent for details.
      <br />Experimental ratings for attack (ATK) and clean sheets (CS) use {fixtures.difficulty.basis} from
      {' '}{fixtures.difficulty.matches} completed matches. They do not affect predictions.</p>}
    <div style={{ overflowX: 'auto' }}>
      <table><caption>Upcoming deadlines and opponents</caption>
        <thead><tr><th>Club</th>{rounds.map(r => <th key={r.week}>GW{r.week}<br />{date(r.deadline)}</th>)}</tr></thead>
        <tbody>{Object.entries(market.teams).map(([id, name]) =>
          <tr key={id}><th>{name}</th>{rounds.map(({ week }) => {
            const games = fixtures.games.filter(g => g.week === week && [g.home, g.away].includes(Number(id)));
            return <td key={week}>{!games.length && 'Blank'}{games.length > 1 && 'Double'}
              {games.map(g => <Opponent key={g.id} game={g} team={Number(id)} teams={market.teams}
                difficulty={fixtures.difficulty} />)}</td>;
          })}</tr>)}</tbody>
      </table>
    </div>
    {fixtures.games.filter(g => g.week == null).map(g =>
      <p key={g.id}>Postponed / unassigned · {market.teams[g.home]} v {market.teams[g.away]}</p>)}
    <label>Find player or club <input type="search" value={query} onChange={e => setQuery(e.target.value)} /></label>
    <p>{players.length} players · Showing up to {limit} by price</p>
    {players.sort((a, b) => b.price - a.price).slice(0, limit).map(p =>
      <details key={p.id}><summary>{p.name} · {market.teams[p.team]} · {money(p.price)} · GW {p.change > 0 && '+'}{money(p.change)}</summary>
        <PlayerMinutes key={week} player={p} games={fixtures.games} teams={market.teams}
          feed={minutes} week={week} stale={stale} />
        <p>Owned {p.ownership}% · GW transfers in {p.weekIn} / out {p.weekOut}</p>
        <p>Status {p.status} · Next round {p.chance == null ? 'unknown' : p.chance + '%'} {p.news}</p>
        <p>FPL signal {p.signal == null ? 'unknown' : p.signal + '%'} · Calibration {p.calibrating == null ? 'unknown' : p.calibrating ? 'active' : 'inactive'}
          <br />Locked until {p.lockedUntil ? date(p.lockedUntil) : 'unknown'}
          <br />Projections {p.projections?.map(v => '+' + v.offset + 'd ' + (v.percent == null ? 'unknown' : v.percent + '%')).join(' · ') || 'unknown'}</p>
      </details>)}
    {players.length > limit && <button className="optimize-btn" onClick={() => setLimit(limit + 20)}>Show more players</button>}
  </>;
}

export default function LiveMarket({ token, performance = false }) {
  const [open, setOpen] = useState(false);
  const [snapshot, setSnapshot] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);
    let active = true;
    fetch(apiOrigin + '/api/v1/me/optimizations/market', {
      headers: { Authorization: 'Bearer ' + token }, cache: 'no-store', redirect: 'error', signal: controller.signal,
    }).then(async response => {
      const data = response.ok && await response.json();
      if (!data?.market || !data?.fixtures) throw new Error();
      if (active) { setSnapshot(data); setFailed(false); }
    }).catch(() => { if (active) setFailed(true); }).finally(() => clearTimeout(timeout));
    return () => { active = false; clearTimeout(timeout); controller.abort(); };
  }, [open, token]);
  return <details className="live-market" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{performance ? 'Forecast performance' : 'Live prices and fixtures'}</summary>
    {failed && <p>Refresh unavailable. Reopen to retry.</p>}
    {performance ? open && <Performance feed={snapshot?.performance} loading={open && !failed && !snapshot} /> : snapshot ? <MarketView snapshot={snapshot} /> : !failed && open && <p>Loading market…</p>}
  </details>;
}
