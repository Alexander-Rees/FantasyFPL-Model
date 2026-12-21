import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import axios from 'axios';
import RAGChat from './RAGChat';

function ask(props) {
  render(<MemoryRouter><RAGChat {...props} /></MemoryRouter>);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: '  Who should I captain?  ' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));
}

afterEach(() => {
  localStorage.clear();
  jest.clearAllMocks();
});

test('team tools use JWT identity, show a collapsible trace and link to sources', async () => {
  localStorage.setItem('token', 'test-token');
  axios.post.mockResolvedValueOnce({ data: {
    answer: 'Captain Palmer.',
    trace: [{ tool: 'get_user_squad', status: 'succeeded' }],
    sources: [{ title: 'Preview', url: 'https://example.org/preview' }]
  } });
  ask({ agent: true, teamContext: { players: [{ name: 'Smith' }] } });
  expect(await screen.findByText('Captain Palmer.')).toBeInTheDocument();
  expect(axios.post).toHaveBeenCalledWith(
    expect.stringMatching(/\/api\/v1\/agent\/chat$/), { query: 'Who should I captain?' },
    expect.objectContaining({ headers: { Authorization: 'Bearer test-token', Prefer: 'respond-async' } })
  );
  const trace = screen.getByText('Tool activity (1)');
  expect(trace.parentElement.open).toBe(false);
  fireEvent.click(trace);
  expect(trace.parentElement.open).toBe(true);
  expect(screen.getByText('get_user_squad')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Preview' })).toHaveAttribute('href', 'https://example.org/preview');
});

test('article chat retains team context and ignores unsafe citation links', async () => {
  axios.post.mockResolvedValueOnce({ data: {
    answer: 'Check the fixtures.',
    sources: [{ title: 'Analysis', gameweek: 15, url: 'javascript:void(0)' }]
  } });
  ask({ teamContext: { players: [{ name: 'Smith' }], budget: 95, freeTransfers: 1 } });
  expect(await screen.findByText(/Analysis.*GW15/)).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Analysis' })).not.toBeInTheDocument();
  expect(axios.post).toHaveBeenCalledWith(expect.stringMatching(/\/api\/v1\/query$/), {
    query: 'Who should I captain?', include_sources: true,
    user_context: { team_players: [{ name: 'Smith' }], budget: 95, free_transfers: 1 }
  }, expect.objectContaining({ headers: { Authorization: null }, timeout: 20000, signal: expect.anything() }));
});

test('team tools never send a query without a signed-in session', async () => {
  ask({ agent: true });
  expect(await screen.findByRole('alert')).toHaveTextContent(/sign in again/i);
  expect(axios.post).not.toHaveBeenCalled();
});

test('assistant polls the authenticated job and displays the completed turn', async () => {
  localStorage.setItem('token', 'test-token');
  axios.post.mockResolvedValueOnce({ status: 202, data: { jobId: 'turn-1' } });
  axios.get.mockResolvedValueOnce({ data: { status: 'succeeded', result: { answer: 'Completed turn' } } });
  ask({ agent: true });
  expect(await screen.findByText('Completed turn', {}, { timeout: 3500 })).toBeVisible();
  expect(axios.get).toHaveBeenCalledWith(
    expect.stringMatching(/agent\/jobs\/turn-1$/),
    expect.objectContaining({ headers: { Authorization: 'Bearer test-token' } })
  );
});
