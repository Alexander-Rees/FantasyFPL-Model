import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useSelector, useDispatch } from 'react-redux';
import { logoutUser } from '../actions/authActions';
import { Link } from 'react-router-dom';
import RAGChat from './RAGChat';
import './TeamManagement.css';

const API = (process.env.REACT_APP_API_BASE_URL || 'http://localhost:8081').replace(/\/$/, '') + '/api/v1';

function waitForPoll(delay, signal) {
  return new Promise((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer);
      reject(new Error('Polling cancelled'));
    };
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', abort);
      resolve();
    }, delay);
    signal.addEventListener('abort', abort, { once: true });
  });
}

const TeamManagement = () => {
  const [fplEntryId, setFplEntryId] = useState('');
  const [isImporting, setIsImporting] = useState(false);
  const [importMessage, setImportMessage] = useState('');
  const [teamData, setTeamData] = useState(null);
  const [loading, setLoading] = useState(false);

  // Optimization states
  const optimization = useRef(null);
  const [jobStatus, setJobStatus] = useState('');
  const isOptimizing = Boolean(jobStatus);
  const [optimizationResult, setOptimizationResult] = useState(null);
  const [optimizationError, setOptimizationError] = useState('');
  const [optimizationSettings, setOptimizationSettings] = useState({
    budget: 100.0,
    freeTransfers: 1,
    formation: '3-4-3',
    lockedPlayers: [],
    avoidPlayers: []
  });

  // Tab state
  const [activeTab, setActiveTab] = useState('myTeam');

  const { user, isAuthenticated } = useSelector(state => state.auth);
  const dispatch = useDispatch();

  const fetchTeamData = useCallback(async () => {
    if (!user) return;

    try {
      setLoading(true);
      const token = localStorage.getItem('token');
      console.log('Fetching team data for user ID:', user.id);
      const response = await fetch(`${API}/team/players?userId=${user.id}`, {
        headers: {
          'Authorization': `Bearer ${token}`,
          'Content-Type': 'application/json'
        }
      });

      console.log('Team data response status:', response.status);
      if (response.ok) {
        const data = await response.json();
        console.log('Team data received:', data);
        setTeamData(data);
      } else {
        console.error('Failed to fetch team data:', response.status);
      }
    } catch (error) {
      console.error('Error fetching team data:', error);
    } finally {
      setLoading(false);
    }
  }, [user]);

  useEffect(() => {
    if (isAuthenticated && user) {
      fetchTeamData();
    }
  }, [isAuthenticated, user, fetchTeamData]);

  const handleImportTeam = async (e) => {
    e.preventDefault();
    if (!fplEntryId.trim()) {
      setImportMessage('Please enter a valid FPL Entry ID');
      return;
    }

    setIsImporting(true);
    setImportMessage('');

    try {
      const token = localStorage.getItem('token');
      console.log('Importing team for user ID:', user.id);
      console.log('User object:', user);
      const response = await fetch(`${API}/team/import/fpl-entry?userId=${user.id}`, {
        method: 'POST',
        headers: {
          'Authorization': `Bearer ${token}`,
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({ entryId: parseInt(fplEntryId) })
      });

      if (response.ok) {
        const data = await response.json();
        setImportMessage(`Team imported successfully! Team: ${data.name}`);
        setFplEntryId('');
        // Refresh team data
        fetchTeamData();
      } else {
        // Try to parse error response, but handle empty responses gracefully
        let errorMessage = 'Unknown error';
        try {
          const text = await response.text();
          if (text) {
            const errorData = JSON.parse(text);
            errorMessage = errorData.message || errorMessage;
          } else {
            errorMessage = `Import failed with status ${response.status}`;
          }
        } catch (parseError) {
          errorMessage = `Import failed with status ${response.status}`;
        }
        setImportMessage(`Import failed: ${errorMessage}`);
      }
    } catch (error) {
      console.error('Import error:', error);
      setImportMessage(`Import failed: ${error.message}`);
    } finally {
      setIsImporting(false);
    }
  };

  useEffect(() => {
    setJobStatus('');
    setOptimizationError('');
    setOptimizationResult(null);
    return () => {
      optimization.current?.abort();
      optimization.current = null;
    };
  }, [user?.id, isAuthenticated]);

  const handleOptimizeTeam = async () => {
    if (optimization.current || !teamData?.length) return;
    const controller = new AbortController();
    optimization.current = controller;
    const { signal } = controller;
    const started = Date.now();
    const timeout = setTimeout(() => {
      controller.abort();
      optimization.current = null;
      setJobStatus('');
      setOptimizationError('Optimization timed out after two minutes. Please try again.');
    }, 120000);
    signal.addEventListener('abort', () => clearTimeout(timeout), { once: true });
    setJobStatus('Submitting request…');
    setOptimizationError('');
    setOptimizationResult(null);

    try {
      const headers = { Authorization: `Bearer ${localStorage.getItem('token')}` };
      const response = await fetch(`${API}/team/optimize?userId=${user.id}`, {
        method: 'POST',
        headers: { ...headers, 'Content-Type': 'application/json' },
        body: JSON.stringify(optimizationSettings),
        signal
      });
      if (!response.ok) throw new Error(`Could not start optimization (HTTP ${response.status}).`);
      let job = await response.json();
      const jobId = job.jobId;
      if (!jobId) throw new Error('Missing optimization job ID.');
      while (!signal.aborted && ['queued', 'running'].includes(job.status)) {
        setJobStatus(job.status === 'queued' ? 'Queued for optimization…' : 'Calculating your lineup…');
        const elapsed = Date.now() - started;
        await waitForPoll(elapsed < 10000 ? 1000 : elapsed < 30000 ? 2000 : 5000, signal);
        const status = await fetch(`${API}/jobs/${encodeURIComponent(jobId)}`, {
          headers, signal, cache: 'no-store'
        });
        if (status.status === 404) throw new Error('Job unavailable or expired. Please try again.');
        if (!status.ok) throw new Error(`Could not check optimization (HTTP ${status.status}).`);
        job = await status.json();
      }
      if (signal.aborted) return;
      if (job.status !== 'succeeded' || !job.result) {
        throw new Error(job.error || 'No lineup was returned. Please try again.');
      }
      setOptimizationResult(job.result);
      setActiveTab('optimized');
    } catch (error) {
      if (!signal.aborted) setOptimizationError(`Optimization failed: ${error.message}`);
    } finally {
      clearTimeout(timeout);
      if (optimization.current === controller) {
        optimization.current = null;
        setJobStatus('');
      }
    }
  };

  const handleLogout = () => {
    dispatch(logoutUser());
  };

  if (!isAuthenticated || !user) {
    return (
      <div className="team-management">
        <div className="auth-required">
          <h2>Authentication Required</h2>
          <p>Please log in to manage your team.</p>
        </div>
      </div>
    );
  }

  return (
    <div className="team-management">
      <div className="team-header">
        <div className="user-info">
          <h2>Welcome, {user.name || 'User'}</h2>
        </div>
        <Link className="logout-btn" to="/news">FPL News</Link>
        <button className="logout-btn" onClick={handleLogout}>
          Logout
        </button>
      </div>

      {/* RAG Chat Component - pass team context */}
      <RAGChat 
        teamContext={{
          players: teamData || [],
          budget: optimizationSettings.budget,
          freeTransfers: optimizationSettings.freeTransfers,
        }}
      />

      <div className="team-content">
        {/* Only show import section if no team data */}
        {(!teamData || teamData.length === 0) && (
          <div className="import-section">
            <h3>Import Your FPL Team</h3>
            <p className="import-description">
              Enter your Fantasy Premier League Entry ID to import your current team.
              You can find this in your FPL profile URL or team page.
            </p>

            <form onSubmit={handleImportTeam} className="import-form">
              <div className="input-group">
                <label htmlFor="fplEntryId">FPL Entry ID:</label>
                <input
                  type="number"
                  id="fplEntryId"
                  value={fplEntryId}
                  onChange={(e) => setFplEntryId(e.target.value)}
                  placeholder="e.g., 4084655"
                  disabled={isImporting}
                  required
                />
              </div>
              <button
                type="submit"
                className="import-btn"
                disabled={isImporting || !fplEntryId.trim()}
              >
                {isImporting ? 'Importing...' : 'Import Team'}
              </button>
            </form>

            {importMessage && (
              <div className={`import-message ${importMessage.includes('successfully') ? 'success' : 'error'}`}>
                {importMessage}
              </div>
            )}
          </div>
        )}

        {/* Tab Navigation */}
        {teamData && teamData.length > 0 && (
          <div className="tabs-container">
            <div className="tabs">
              <button
                className={`tab ${activeTab === 'myTeam' ? 'active' : ''}`}
                onClick={() => setActiveTab('myTeam')}
              >
                My Team
              </button>
              <button
                className={`tab ${activeTab === 'optimized' ? 'active' : ''}`}
                onClick={() => setActiveTab('optimized')}
              >
                Optimized Predictions
              </button>
            </div>

            {jobStatus && <p role="status">{jobStatus}</p>}
            {optimizationError && <div role="alert" className="optimization-error">{optimizationError}</div>}

            {/* My Team Tab */}
            {activeTab === 'myTeam' && (
              <div className="tab-content">
                <div className="team-header-section">
                  <h3>My Team</h3>
                  {teamData && teamData.length > 0 && (
                    <button
                      className="optimize-btn"
                      onClick={handleOptimizeTeam}
                      disabled={isOptimizing}
                    >
                      {isOptimizing ? 'Optimizing...' : 'Optimize Team'}
                    </button>
                  )}
                </div>
                {loading ? (
                  <div className="loading">Loading team data...</div>
                ) : teamData && teamData.length > 0 ? (
                  <div className="team-table-container">
                    <table className="team-table">
                      <thead>
                        <tr>
                          <th>Name</th>
                          <th>Position</th>
                          <th>Team</th>
                          <th>Value</th>
                          <th>Total Points</th>
                          <th>Predicted Points</th>
                        </tr>
                      </thead>
                      <tbody>
                        {teamData.map((player, index) => (
                          <tr key={player.id || index}>
                            <td className="player-name-cell">{player.name}</td>
                            <td>{player.position}</td>
                            <td>{player.team}</td>
                            <td>£{player.value}m</td>
                            <td>{player.totalPoints}</td>
                            <td>{player.predictedPoints > 0 ? player.predictedPoints.toFixed(1) : '-'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="no-team">
                    <p>No team imported yet. Use the form above to import your FPL team.</p>
                  </div>
                )}
              </div>
            )}

            {/* Optimized Predictions Tab */}
            {activeTab === 'optimized' && (
              <div className="tab-content">
                {/* Optimization Settings */}
                <div className="optimization-settings">
                  <h3>Optimization Settings</h3>
                  <div className="settings-grid">
                    <div className="setting-group">
                      <label htmlFor="budget">Budget (M):</label>
                      <input
                        type="number"
                        id="budget"
                        disabled={isOptimizing}
                        value={optimizationSettings.budget}
                        onChange={(e) => setOptimizationSettings({
                          ...optimizationSettings,
                          budget: parseFloat(e.target.value) || 100.0
                        })}
                        min="50"
                        max="200"
                        step="0.1"
                      />
                    </div>
                    <div className="setting-group">
                      <label htmlFor="freeTransfers">Free Transfers:</label>
                      <input
                        type="number"
                        id="freeTransfers"
                        disabled={isOptimizing}
                        value={optimizationSettings.freeTransfers}
                        onChange={(e) => setOptimizationSettings({
                          ...optimizationSettings,
                          freeTransfers: parseInt(e.target.value) || 1
                        })}
                        min="0"
                        max="15"
                      />
                    </div>
                    <div className="setting-group">
                      <label htmlFor="formation">Formation:</label>
                      <select
                        id="formation"
                        disabled={isOptimizing}
                        value={optimizationSettings.formation}
                        onChange={(e) => setOptimizationSettings({
                          ...optimizationSettings,
                          formation: e.target.value
                        })}
                      >
                        <option value="3-4-3">3-4-3</option>
                        <option value="3-5-2">3-5-2</option>
                        <option value="4-4-2">4-4-2</option>
                        <option value="4-3-3">4-3-3</option>
                        <option value="5-4-1">5-4-1</option>
                      </select>
                    </div>
                  </div>
                  <button
                    className="optimize-btn"
                    onClick={handleOptimizeTeam}
                    disabled={isOptimizing}
                  >
                    {isOptimizing ? 'Optimizing...' : 'Optimize Team'}
                  </button>
                </div>

                {/* Optimization Results */}
                {optimizationResult && (
                  <div className="optimization-results">
                    <h3>AI Optimization Results</h3>

                    <div className="results-summary">
                      <div className="summary-item">
                        <span className="summary-label">Total Value:</span>
                        <span className="summary-value">£{optimizationResult.totalValue?.toFixed(1)}M</span>
                      </div>
                      <div className="summary-item">
                        <span className="summary-label">Expected Points:</span>
                        <span className="summary-value">{optimizationResult.totalPoints?.toFixed(0)} pts</span>
                      </div>
                      <div className="summary-item">
                        <span className="summary-label">Formation:</span>
                        <span className="summary-value">{optimizationResult.formation}</span>
                      </div>
                    </div>

                    {optimizationResult.captain && (
                      <div className="captain-section">
                        <h4>Captain: {optimizationResult.captain.name}</h4>
                        <p>{optimizationResult.captain.position} • {optimizationResult.captain.team} • £{optimizationResult.captain.value}M • {optimizationResult.captain.totalPoints} pts</p>
                      </div>
                    )}

                    {optimizationResult.viceCaptain && optimizationResult.viceCaptain.id !== optimizationResult.captain?.id && (
                      <div className="vice-captain-section">
                        <h4>Vice-Captain: {optimizationResult.viceCaptain.name}</h4>
                        <p>{optimizationResult.viceCaptain.position} • {optimizationResult.viceCaptain.team} • £{optimizationResult.viceCaptain.value}M • {optimizationResult.viceCaptain.totalPoints} pts</p>
                      </div>
                    )}

                    {optimizationResult.transfers && optimizationResult.transfers.length > 0 && (
                      <div className="transfers-section">
                        <h4>Transfer Suggestions</h4>
                        <div className="transfers-list">
                          {optimizationResult.transfers.map((transfer, index) => (
                            <div key={index} className="transfer-item">
                              <div className="transfer-out">
                                <span className="transfer-label">OUT:</span>
                                <span className="transfer-player">{transfer.playerOut?.name}</span>
                                <span className="transfer-details">({transfer.playerOut?.position}, £{transfer.playerOut?.value}M)</span>
                              </div>
                              <div className="transfer-arrow">→</div>
                              <div className="transfer-in">
                                <span className="transfer-label">IN:</span>
                                <span className="transfer-player">{transfer.playerIn?.name}</span>
                                <span className="transfer-details">({transfer.playerIn?.position}, £{transfer.playerIn?.value}M)</span>
                              </div>
                              <div className="transfer-cost">
                                <span className="cost-label">Cost:</span>
                                <span className="cost-value">£{transfer.cost?.toFixed(1)}M</span>
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {optimizationResult.optimalTeam && optimizationResult.optimalTeam.length > 0 && (
                      <div className="optimal-team-section">
                        <h4>Optimal Team</h4>
                        <div className="team-table-container">
                          <table className="team-table">
                            <thead>
                              <tr>
                                <th>Name</th>
                                <th>Position</th>
                                <th>Team</th>
                                <th>Value</th>
                                <th>Total Points</th>
                                <th>Predicted Points</th>
                              </tr>
                            </thead>
                            <tbody>
                              {optimizationResult.optimalTeam.map((player, index) => (
                                <tr key={player.id || index}>
                                  <td className="player-name-cell">{player.name}</td>
                                  <td>{player.position}</td>
                                  <td>{player.team}</td>
                                  <td>£{player.value}m</td>
                                  <td>{player.totalPoints}</td>
                                  <td>{player.predictedPoints > 0 ? player.predictedPoints.toFixed(1) : '-'}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

export default TeamManagement;
