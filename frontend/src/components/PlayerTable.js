import React from 'react';

// Both local and hosted squad screens use the original team table and styling.
export default function PlayerTable({ players, readOnly = false }) {
  return <div className="team-table-container"><table className={`team-table${readOnly ? " saved-squad-table" : ""}`}>
    <thead><tr><th>Name</th><th>Position</th><th>Team</th>
      {!readOnly && <><th>Value</th><th>Total Points</th><th>Predicted Points</th></>}
    </tr></thead>
    <tbody>{players.map((player, index) => <tr key={player.id ?? index}>
      <td className="player-name-cell">{player.name}</td><td>{player.position}</td><td>{player.team}</td>
      {!readOnly && <><td>£{player.value}m</td><td>{player.totalPoints}</td>
        <td>{player.predictedPoints > 0 ? player.predictedPoints.toFixed(1) : '-'}</td></>}
    </tr>)}</tbody>
  </table></div>;
}
