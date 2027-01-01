import React, { useState } from 'react';
import Affordability from './Affordability';
import './OptimalPitch.css';

const money = n => n == null ? 'Price unknown' : '£' + (n / 10).toFixed(1) + 'm';

export default function OptimalPitch({ result, live, reload, busy }) {
  const { startingXi, bench, budget, predictedPoints, captainId, viceCaptainId } = result;
  const [list, setList] = useState(false);
  const [selected, select] = useState(null);
  const role = p => p.id === captainId ? 'C' : p.id === viceCaptainId ? 'VC' : '';
  const row = (players, reserves = false) => <div className="ot-row">
    {players.map((p, i) => <button key={p.id} aria-pressed={selected === p} onClick={() => select(p)}>
      <span>{reserves ? (i ? 'Sub ' + i : 'GK') : p.position} {role(p) && <b>{role(p)}</b>}</span>
      <strong>{p.name}</strong><small>{p.predictedPoints.toFixed(1)} pts</small>
    </button>)}
  </div>;
  const best = result.comparison.currentSquadBestPoints;
  return <section className="ot" aria-label="Optimal squad">
    <div className="ot-score">
      <div><small>Projected points</small><strong>{predictedPoints.toFixed(1)}</strong></div>
      <div><small>Formation</small><strong>{result.formation}</strong></div>
      <div><small>Spent</small><strong>{money(budget.squadValueTenths)}</strong></div>
      <div><small>Left</small><strong>{money(budget.remainingTenths)}</strong></div>
    </div>
    {Number.isFinite(best) && <p>Your best XI scores {best.toFixed(1)} projected points.
      {' '}Difference {(predictedPoints - best).toFixed(1)} pts.</p>}
    <div className="ot-controls"><strong>Starting XI</strong>
      <button onClick={() => setList(!list)}>{list ? 'Show pitch' : 'Show list'}</button></div>
    {list ? <div className="ot-list"><table><thead><tr><th>Player</th><th>Club</th><th>Price</th><th>Pts</th></tr></thead>
      <tbody>{[...startingXi, ...bench].map((p,i) => <tr key={p.id}>
        <th scope="row">{i >= 11 && 'Bench ' + (i - 10) + ' · '}{p.position} · {p.name} {role(p)}</th>
        <td>{p.team}</td><td>{money(p.priceTenths)}</td><td>{p.predictedPoints.toFixed(1)}</td>
      </tr>)}</tbody></table></div> : <>
      <div className="ot-field">{['GK', 'DEF', 'MID', 'FWD'].map(pos =>
        <React.Fragment key={pos}>{row(startingXi.filter(p => p.position === pos))}</React.Fragment>)}</div>
      <div className="ot-bench"><strong>Bench in order</strong>{row(bench, true)}</div>
      <p aria-live="polite">{selected ? [selected.name, selected.team, money(selected.priceTenths),
        selected.predictedPoints.toFixed(2) + ' pts'].join(' · ') : 'Select a player for club, price and points.'}</p>
    </>}
    <p>Captain (C) scores twice. Vice-captain (VC) and bench substitutions are not simulated.
      Bench points have a 1% weight in selection and are excluded from the displayed total.</p>
    <Affordability result={result} live={live} reload={reload} busy={busy} />
  </section>;
}
