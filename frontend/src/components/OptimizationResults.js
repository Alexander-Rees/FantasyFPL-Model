import React from 'react';
import PlayerTable from './PlayerTable';

const price = value => value == null ? 'Price unknown' : `£${value}M`;

function Leader({ role, player }) {
  return <div className={role === 'Captain' ? 'captain-section' : 'vice-captain-section'}>
    <h4>{role}: {player.name}</h4>
    <p>{player.position} • {player.team} • {price(player.value)} • {player.totalPoints} pts</p>
  </div>;
}

// The original results layout, shared by the local and hosted team screens.
export default function OptimizationResults({ result, summary, exact = false, children }) {
  const { captain, viceCaptain, transfers, optimalTeam, bench } = result;
  const items = summary || [
    ['Total Value:', `£${result.totalValue?.toFixed(1)}M`],
    ['Expected Points:', `${result.totalPoints?.toFixed(0)} pts`],
    ['Formation:', result.formation],
  ];
  return <div className="optimization-results">
    <h3>AI Optimization Results</h3>
    <div className="results-summary">
      {items.map(([label, value]) => <div className="summary-item" key={label}>
        <span className="summary-label">{label}</span>
        <span className="summary-value">{value}</span>
      </div>)}
    </div>
    {children}
    {captain && <Leader role="Captain" player={captain} />}
    {viceCaptain && viceCaptain.id !== captain?.id && <Leader role="Vice-Captain" player={viceCaptain} />}
    {transfers?.length > 0 && <div className="transfers-section">
      <h4>Transfer Suggestions</h4>
      <div className="transfers-list">
        {transfers.map((transfer, index) => <div key={index} className="transfer-item">
          <div className="transfer-out">
            <span className="transfer-label">OUT:</span>
            <span className="transfer-player">{transfer.playerOut?.name}</span>
            <span className="transfer-details">({transfer.playerOut?.position}, {price(transfer.playerOut?.value)})</span>
          </div>
          <div className="transfer-arrow">→</div>
          <div className="transfer-in">
            <span className="transfer-label">IN:</span>
            <span className="transfer-player">{transfer.playerIn?.name}</span>
            <span className="transfer-details">({transfer.playerIn?.position}, {price(transfer.playerIn?.value)})</span>
          </div>
          <div className="transfer-cost">
            <span className="cost-label">Cost:</span>
            <span className="cost-value">{transfer.cost < 0 && '-'}£{Math.abs(transfer.cost).toFixed(1)}M</span>
          </div>
        </div>)}
      </div>
    </div>}
    {optimalTeam?.length > 0 && <div className="optimal-team-section">
      <h4>Optimal Team</h4>
      <PlayerTable players={optimalTeam} lineup={exact} />
    </div>}
    {bench?.length > 0 && <div className="optimal-team-section">
      <h4>Bench in order</h4>
      <PlayerTable players={bench} lineup={exact} />
    </div>}
  </div>;
}
