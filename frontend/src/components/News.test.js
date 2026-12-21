import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import News from './News';

const ok = body => ({ ok: true, json: async () => body });
const players = [
  { id: 1, name: 'Smith', team: 'Arsenal', position: 'MID', status: 'i', news: 'Ankle injury', chance_of_playing_next_round: 0 },
  { id: 2, name: 'Smith', team: 'Fulham', position: 'DEF', status: 'd', chance_of_playing_next_round: null },
  { id: 3, name: 'Green', team: 'Fulham', position: 'GK', status: 'a', news: '' }
];

const original = global.fetch;
afterEach(() => { global.fetch = original; });

test('availability reports filter by club and distinguish zero from unknown chances', async () => {
  global.fetch = jest.fn()
    .mockResolvedValueOnce(ok({ players, current_gameweek: { id: 16 } }))
    .mockResolvedValueOnce({ ok: false });
  render(<MemoryRouter><News /></MemoryRouter>);
  expect(await screen.findByText(/0% chance/)).toBeInTheDocument();
  expect(screen.getByText(/Gameweek 16/)).toBeInTheDocument();
  expect(screen.getByText('Doubtful')).toBeInTheDocument();
  expect(screen.queryByText('Green')).not.toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent(/Articles unavailable/);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'fulham' } });
  expect(screen.queryByText(/Ankle injury/)).not.toBeInTheDocument();
  expect(screen.getByText('Smith')).toBeInTheDocument();
});

test('reading remains available during player outage and only lists distinct HTTP links', async () => {
  const article = { metadata: { title: 'Team report', url: 'https://example.org/report', gameweek: 15 } };
  global.fetch = jest.fn()
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce(ok({ results: [article, article, { metadata: { title: 'Bad URL', url: 'javascript:void(0)' } }] }))
    .mockResolvedValueOnce(ok({ players: [] }))
    .mockResolvedValueOnce(ok({ results: [] }));
  render(<MemoryRouter><News /></MemoryRouter>);
  expect(await screen.findByRole('link', { name: 'Team report' })).toHaveAttribute('href', article.metadata.url);
  expect(screen.queryByText('Bad URL')).not.toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent(/Player updates unavailable/);
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  expect(await screen.findByText('No matching player updates.')).toBeInTheDocument();
  expect(screen.getByText('No related articles found.')).toBeInTheDocument();
});
