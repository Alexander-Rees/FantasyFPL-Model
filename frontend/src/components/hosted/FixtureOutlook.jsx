import React, { useState } from 'react';

const local = stamp => new Date(stamp).toLocaleString();

export function MinutesStamp({ feed, now, stale }) {
  if (!feed?.published) return <p>Expected minutes unavailable. You can enter a temporary estimate below.</p>;
  const age = Math.max(0, Math.floor((now - Date.parse(feed.published)) / 60000));
  return <section className="minutes-stamp">
    <strong>GW{feed.week} expected minutes{stale && ' · Stale'}</strong>
    <p>Adapted from <a href="https://sidelinequant.com">Sideline Quant</a> · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>
      <br />Published {Math.floor(age / 60)}h {age % 60}m ago · {feed.covered}/{feed.eligible} player fixtures
      <br />Checked {local(feed.checked)} · Changed {local(feed.changed)}</p>
    {stale && <p>Last available figures only. Check the gameweek before using them.</p>}
  </section>;
}

export function PlayerMinutes({ player, games, feed, stale, week, teams }) {
  const [values, setValues] = useState({});
  const matches = games.filter(g => g.week === week && [g.home, g.away].includes(player.team));
  if (!week || !matches.length) return <p>No assigned fixture for the next round.</p>;
  return <div className="scenario-minutes">
    {matches.map(g => {
      const expected = feed?.week === week ? feed.values?.[player.id]?.[g.id] : null;
      const label = teams[g.home === player.team ? g.away : g.home];
      const input = values[g.id] || '';
      const valid = input !== '' && Number(input) >= 0 && Number(input) <= 90;
      return <div key={g.id}>
        <p>GW{week} v {label} · Expected minutes {expected == null ? 'unknown' :
          expected.toFixed(1) + (stale ? ' (stale)' : '')}</p>
        <label>What if {player.name} plays
          <input type="number" aria-label={'Scenario minutes for ' + player.name + ' v ' + label}
            min="0" max="90" value={input} placeholder="0–90"
            onChange={event => setValues({ ...values, [g.id]: event.target.value })} /> minutes?</label>
        {input && <p>{valid ? 'Scenario only · ' + Number(input) + ' minutes' +
          (expected != null && !stale ? ' (' + (Number(input) - expected).toFixed(1) + ' vs projection)' : '')
          : 'Enter 0 to 90 minutes.'}</p>}
      </div>;
    })}
    <small>Temporary estimate only. No changes to forecasts or optimization.</small>
  </div>;
}

function Details({ rating: r }) {
  const percent = n => Math.round(n * 100) + '%';
  return <div className="rating-detail">
    Opponent vs league average
    <br />Attack {percent(r.opponentAttack)}
    <br />Conceded {percent(r.opponentConcessions)}
    <br />Venue {percent(r.venue - 1)} · Rest {percent(r.rest)}
    {r.missing.map((p, i) => <p key={i}>{p.name} out · weaker {p.side}.
      {' '}{p.cover ? 'Possible cover ' + p.cover : 'Cover unknown'}.</p>)}
  </div>;
}

export function Opponent({ game, team, teams, difficulty }) {
  const home = game.home === team;
  const r = difficulty?.ratings?.[game.id]?.[home ? 0 : 1];
  const label = teams[home ? game.away : game.home] + (home ? ' (H)' : ' (A)') + (!game.kickoff ? ' TBC' : '');
  if (!r) return <div>{label}</div>;
  return <details className="fixture-cell"><summary>
    {label}<br />FPL {r.official ?? '—'}
    <span><b data-rating={r.attack}>ATK {r.attack}</b> <b data-rating={r.clean}>CS {r.clean}</b></span>
  </summary>
    {game.kickoff && local(game.kickoff)}
    <Details rating={r} />
  </details>;
}
