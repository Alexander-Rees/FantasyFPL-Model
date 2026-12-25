import React from 'react';

// Both local and hosted squad screens use the original team table and styling.
// A lineup has a real prediction for everyone, so zero is shown instead of a dash.
export default function PlayerTable({ players, readOnly = false, lineup = false }) {
  const layout = readOnly ? ' saved-squad-table' : lineup ? ' lineup-table' : '';
  return <div className="team-table-container"><table className={`team-table${layout}`}>
    <thead><tr><th>Name</th><th>Position</th><th>Team</th>
      {!readOnly && <><th>Value</th><th>Total Points</th><th>Predicted Points</th></>}
    </tr></thead>
    <tbody>{players.map((player, index) => <tr key={player.id ?? index}>
      <td className="player-name-cell">{player.name}</td><td>{player.position}</td><td>{player.team}</td>
      {!readOnly && <><td>{lineup && player.value == null ? '-' : `£${player.value}m`}</td><td>{player.totalPoints}</td>
        <td>{lineup || player.predictedPoints > 0 ? player.predictedPoints.toFixed(1) : '-'}</td></>}
    </tr>)}</tbody>
  </table></div>;
}
