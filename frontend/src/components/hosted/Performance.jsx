import React, { useState } from 'react';
import replays from './replaySummary.json';
import report from './historySummary.json';

const total = field => report.seasons.reduce((sum, item) => sum + item[field], 0).toLocaleString('en-GB');
const date = value => new Date(value).toLocaleString('en-GB');

export default function Performance({ feed, loading }) {
  const [season, select] = useState(report.seasons[report.seasons.length - 1].season);
  const replay = replays.find(item => item.season === season);
  const { models, sample, weeks } = report.seasons.find(item => item.season === season);
  return <section className="performance">
    <h3>Pre-deadline forecasts</h3>
    {feed ? <p><strong>GW{feed.week} saved</strong> · {feed.forecastCount} model forecasts · {feed.officialCount} FPL estimates
      <br />Captured {date(feed.checked)} · Deadline {date(feed.deadline)} (local time)
      <br />Release {feed.release} · Updates close five minutes before the deadline.</p>
      : <p>{loading ? 'Checking latest snapshot…' : 'No snapshot confirmed.'}</p>}
    <p>Live accuracy is pending a local comparison with checked results.</p>
    <h3>Historical baselines</h3>
    <p>{total('fixtures')} matches · {total('sample')} paired player-gameweeks across {report.seasons.length} seasons</p>
    <label>Season <select value={season} onChange={event => select(event.target.value)}>
      {[...report.seasons].reverse().map(item => <option key={item.season}>{item.season}</option>)}
    </select></label>
    <p>{sample.toLocaleString('en-GB')} paired observations · {weeks} rounds with matches</p>
    <table><thead><tr><th>Baseline</th><th>MAE</th><th>RMSE</th><th>Bias</th></tr></thead>
      <tbody>{[['season_mean', 'Season so far'], ['last_five', 'Last five']].map(([key, title]) =>
        <tr key={key}><th scope="row">{title}</th>
          {['mae','rmse','bias'].map(metric => <td key={metric}>{models[key][metric].toFixed(3)}</td>)}</tr>)}</tbody>
    </table>
    <p>Lower mean absolute error (MAE) is better. Root mean squared error (RMSE) weighs large misses more heavily.
      Positive bias means overprediction. All values are in FPL points.</p>
    <p>These reconstructed averages use at least five prior recorded rounds. Doubles count together,
      zero-minute players count and blanks are omitted. These results do not measure the production model.</p>
    {replay && <>
      <h3>Walk-forward replay · GW{replay.first}–{replay.last}</h3>
      <p>{replay.sample.toLocaleString('en-GB')} of {replay.recorded.toLocaleString('en-GB')} recorded player-gameweeks
        had five prior rounds and a previous appearance. All three methods use this same group.</p>
      <table><thead><tr><th>Method</th><th>MAE</th><th>RMSE</th><th>Bias</th></tr></thead>
        <tbody>{[['forest', 'Forest'], ['mean', 'Season so far'], ['form', 'Last five']].map(([key, title]) =>
          <tr key={key}><th scope="row">{title}</th>
            {['mae','rmse','bias'].map(metric => <td key={metric}>{replay.models[key][metric].toFixed(3)}</td>)}</tr>)}</tbody>
      </table>
      <p>Each week the forest refits on earlier rounds using prior prices and recorded player statistics.
        {!replay.position && ' Player positions are unavailable. Clubs come from the opposing roster.'}
        {!replay.expected && ' Expected goals and assists are excluded because coverage is incomplete.'}
        Historical deadline news and availability are missing. Live minutes adjustments are excluded.</p>
      {replay.matched != null && <>
        <h3>Team xG coverage</h3>
        <p>Player xG sums matched the opposing team’s xG conceded within rounding tolerance
          for {replay.matched} of 760 team appearances. Both sides passed in {replay.paired} of 380 matches.</p>
        <p>This checks consistency within the archive. It requires 11 recorded starters and agreement
          among at least two opponents who played 90 minutes. Missing or conflicting values are excluded.
          The replay does not use these team totals.</p>
      </>}
    </>}
    <a href={'https://github.com/vaastav/Fantasy-Premier-League/tree/' + report.revision}>Historical data by Vaastav Anand</a>
  </section>;
}
