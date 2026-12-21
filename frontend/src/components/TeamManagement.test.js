import { act, render, screen, fireEvent } from '@testing-library/react';
import { Provider } from 'react-redux';
import { MemoryRouter } from 'react-router-dom';
import { createStore } from 'redux';
import TeamManagement from './TeamManagement';

const authedState = {
  auth: {
    isAuthenticated: true,
    user: { id: 1, email: 'manager@example.com', name: 'Manager' },
    error: null,
  },
};

function renderTeam() {
  const store = createStore(() => authedState);
  return render(
    <Provider store={store}>
      <MemoryRouter>
        <TeamManagement />
      </MemoryRouter>
    </Provider>
  );
}

beforeEach(() => {
  localStorage.setItem('token', 'test-token');
  global.fetch = jest.fn().mockResolvedValue({
    ok: true,
    json: async () => [],
  });
});

afterEach(() => {
  jest.useRealTimers();
  jest.resetAllMocks();
  localStorage.clear();
});

test('empty teams show the import form without an optimize button', async () => {
  await act(async () => { renderTeam(); });
  expect(screen.getByText(/import your fpl team/i)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /optimize team/i })).not.toBeInTheDocument();
});

const ok = body => ({ ok: true, json: async () => body });

async function startJob() {
  jest.useFakeTimers();
  global.fetch
    .mockResolvedValueOnce(ok([{ id: 1, name: 'Salah', position: 'MID', team: 'LIV', value: 12.5 }]))
    .mockResolvedValueOnce(ok({ jobId: 'job-one', status: 'queued' }));
  const view = renderTeam();
  const button = await screen.findByRole('button', { name: /optimize team/i });
  await act(async () => { fireEvent.click(button); });
  expect(button).toBeDisabled();
  expect(screen.getByRole('status')).toHaveTextContent(/queued/i);
  return view;
}

async function tick(ms) {
  await act(async () => { jest.advanceTimersByTime(ms); });
}

test('polls with authentication and opens the completed lineup', async () => {
  await startJob();
  global.fetch
    .mockResolvedValueOnce(ok({ status: 'running' }))
    .mockResolvedValueOnce(ok({ status: 'succeeded', result: {
      totalPoints: 75, optimalTeam: [{ id: 7, name: 'Palmer', predictedPoints: 8.5 }]
    } }));
  await tick(1000);
  expect(screen.getByRole('status')).toHaveTextContent(/calculating/i);
  expect(global.fetch).toHaveBeenLastCalledWith(expect.stringMatching(/\/api\/v1\/jobs\/job-one$/),
    expect.objectContaining({ headers: { Authorization: 'Bearer test-token' } }));
  await tick(1000);
  expect(screen.getByText('Palmer')).toBeInTheDocument();
  expect(screen.getByText('75 pts')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /optimize team/i })).toBeEnabled();
});

test('failed jobs show a retryable error on the original tab', async () => {
  await startJob();
  global.fetch.mockResolvedValueOnce(ok({ status: 'failed', error: 'Solver unavailable' }));
  await tick(1000);
  expect(screen.getByRole('alert')).toHaveTextContent('Solver unavailable');
  expect(screen.getByRole('button', { name: /optimize team/i })).toBeEnabled();
});

test('unmount cancels polling', async () => {
  const view = await startJob();
  view.unmount();
  await tick(120000);
  expect(global.fetch).toHaveBeenCalledTimes(2);
});

test('deadline aborts even a stalled status request', async () => {
  await startJob();
  global.fetch.mockImplementationOnce(() => new Promise(() => {}));
  await tick(1000);
  await tick(119000);
  expect(global.fetch.mock.calls[2][1].signal.aborted).toBe(true);
  expect(screen.getByRole('alert')).toHaveTextContent(/timed out/i);
  expect(screen.getByRole('button', { name: /optimize team/i })).toBeEnabled();
});

test('polling slows down after ten seconds', async () => {
  await startJob();
  global.fetch.mockResolvedValue(ok({ status: 'running' }));
  for (let i = 0; i < 10; i++) await tick(1000);
  expect(global.fetch).toHaveBeenCalledTimes(12);
  await tick(1000);
  expect(global.fetch).toHaveBeenCalledTimes(12);
  await tick(1000);
  expect(global.fetch).toHaveBeenCalledTimes(13);
});
