import React, { useState } from 'react';
import report from './historySummary.json';

const total = field => report.seasons.reduce((sum, item) => sum + item[field], 0).toLocaleString('en-GB');
const date = value => new Date(value).toLocaleString('en-GB');

export default function Performance({ feed, loading }) {
  const [season, select] = useState(report.seasons[report.seasons.length - 1].season);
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
    <a href={'https://github.com/vaastav/Fantasy-Premier-League/tree/' + report.revision}>Historical data by Vaastav Anand</a>
  </section>;
}
