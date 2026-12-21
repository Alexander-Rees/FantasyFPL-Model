import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import './News.css';

const flask = (process.env.REACT_APP_FLASK_API_URL || 'http://localhost:5001').replace(/\/$/, '');
const llm = (process.env.REACT_APP_LLM_API_URL || 'http://localhost:5002').replace(/\/$/, '');
const labels = { a: 'Available', d: 'Doubtful', i: 'Injured', s: 'Suspended', u: 'Unavailable', n: 'Unavailable' };

function useFeed(url, field, refresh) {
  const [feed, setFeed] = useState({});
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setFeed({});
    const timeout = setTimeout(() => {
      controller.abort();
      setFeed({ error: true });
    }, 20000);
    async function load() {
      try {
        const response = await fetch(url, { signal });
        if (!response.ok) throw new Error('Service unavailable');
        const data = await response.json();
        if (!Array.isArray(data[field])) throw new Error('Invalid feed');
        if (!signal.aborted) setFeed({ data });
      } catch {
        if (!signal.aborted) setFeed({ error: true });
      } finally {
        clearTimeout(timeout);
      }
    }
    load();
    return () => {
      clearTimeout(timeout);
      controller.abort();
    };
  }, [url, field, refresh]);
  return feed;
}

// Retrieval can return several chunks from the same article.
function articles(results) {
  const links = new Map();
  for (const { metadata } of results) {
    if (!metadata?.title || !/^https?:\/\//i.test(metadata.url)) continue;
    links.set(metadata.url, metadata);
  }
  return Array.from(links.values());
}

export default function News() {
  const [refresh, setRefresh] = useState(0);
  const [query, setQuery] = useState('');
  const availability = useFeed(`${flask}/api/players`, 'players', refresh);
  const reading = useFeed(`${llm}/api/v1/retrieve?query=FPL%20injuries%20and%20team%20news&top_k=12`, 'results', refresh);
  const reports = (availability.data?.players || []).filter(player =>
    (player.news || (player.status && player.status !== 'a')) &&
    `${player.name} ${player.team}`.toLowerCase().includes(query.trim().toLowerCase())
  );
  const links = articles(reading.data?.results || []);
  const gameweek = availability.data?.current_gameweek?.id;

  return (
    <main className="fpl-news">
      <header>
        <Link to="/team">← My Team</Link>
        <button onClick={() => setRefresh(value => value + 1)}>Refresh</button>
      </header>
      <h1>FPL News</h1>
      <div className="news-columns">
        <section>
          <h2>Player availability</h2>
          <p>Official FPL updates{gameweek && ` · Gameweek ${gameweek}`}</p>
          {availability.error ? <p role="alert">Player updates unavailable. Try refreshing.</p> :
            !availability.data ? <p role="status">Loading player updates…</p> : (
              <>
                <input type="search" aria-label="Find a player or club" placeholder="Find a player or club"
                  value={query} onChange={event => setQuery(event.target.value)} />
                {!reports.length && <p>No matching player updates.</p>}
                <ul>{reports.map(player => (
                  <li key={player.id}>
                    <strong>{player.name}</strong> · {player.team} · {player.position}
                    <p>{labels[player.status] || 'Update'}
                      {player.chance_of_playing_next_round != null &&
                        ` · ${player.chance_of_playing_next_round}% chance of playing next round`}</p>
                    {player.news && <div>{player.news}</div>}
                  </li>
                ))}</ul>
              </>
            )}
        </section>
        <section>
          <h2>Expert reading</h2>
          {reading.error ? <p role="alert">Articles unavailable. Try refreshing.</p> :
            !reading.data ? <p role="status">Finding related articles…</p> :
            !links.length ? <p>No related articles found.</p> : (
              <ul>{links.map(article => (
                <li key={article.url}>
                  <a target="_blank" rel="noopener noreferrer" href={article.url}>{article.title}</a>
                  <p>{[article.source, article.season, article.gameweek > 0 && `GW ${article.gameweek}`].filter(Boolean).join(' · ')}</p>
                </li>
              ))}</ul>
            )}
        </section>
      </div>
    </main>
  );
}
