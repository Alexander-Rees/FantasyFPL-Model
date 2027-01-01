import React from 'react';
import { render, screen, fireEvent, act, within } from '@testing-library/react';
import { Provider } from 'react-redux';
import store from './store';
import HostedRoutes from './HostedApp';
import { auth } from './hostedClient';

jest.mock('./hostedClient', () => ({
  apiOrigin: 'https://api.example.org',
  auth: { onAuthStateChange: jest.fn(), signOut: jest.fn(), signInWithPassword: jest.fn() }
}));

const API = 'https://api.example.org/api/v1/me/';
const owner = { user: { id: 'one' }, access_token: 'test-token' };
const reply = (status, body) => ({ ok: status < 400, status, json: async () => body });
const player = (id, position, extra) => ({ id, name: `Player ${id}`, position, team: 'Fixture FC', priceTenths: 50 + id,
  totalPoints: id, predictedPoints: 0, ...extra });
const squad = Array.from({ length: 15 }, (_, i) => ({ id: i + 1, name: `Player ${i + 1}`, position: 'MID', team: 'Fixture FC' }));
const context = { season: '2030', squadRevision: 4, predictionVersion: 'model-1', gameweek: null, publishedAt: null,
  bankTenths: null, squadSize: 15, latestJob: null };
const job = (status, extra) => ({ jobId: 'job-1', status, season: '2030', gameweek: null, predictionVersion: 'model-1',
  predictionsPublishedAt: null, squadRevision: 4, errorCode: null, result: null, ...extra });
const finished = extra => job('completed', { finishedAt: '2030-01-01T00:00:00Z', result: {
  mode: 'TRANSFERS', formation: '4-4-2',
  startingXi: Array.from({ length: 11 }, (_, i) => player(i + 1, 'MID', { predictedPoints: i ? 4 : 0 })),
  bench: [player(12, 'GK'), player(13, 'DEF'), player(14, 'MID'), player(15, 'FWD', { priceTenths: null })],
  captainId: 2, viceCaptainId: 3, predictedPoints: 44, comparison: { currentLineupPoints: 40, currentSquadBestPoints: 42 },
  transfers: [{ out: player(99, 'MID'), in: player(2, 'MID'), costTenths: 5 },
    { out: player(98, 'MID'), in: player(3, 'MID'), costTenths: -26 }],
  budget: { limitTenths: 1000, squadValueTenths: 990, remainingTenths: 10, bankTenths: 15, bankSource: 'REQUEST',
    saleValues: 'LISTED_PRICE_ESTIMATE' },
  data: { unusablePlayers: 7, availability: 'NOT_RECORDED' } }, ...extra });

let notify;
let handlers;
beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  history.replaceState(null, '', '/team');
  auth.signOut.mockResolvedValue({ error: null });
  auth.onAuthStateChange.mockImplementation(callback => {
    notify = callback;
    callback('INITIAL_SESSION', null);
    return { data: { subscription: { unsubscribe: jest.fn() } } };
  });
  handlers = {
    'GET squad': () => reply(200, { players: squad, optimizationEnabled: true }),
    'GET optimizations': () => reply(200, context),
    'POST optimizations': () => reply(202, job('queued')),
    'GET optimizations/job-1': () => reply(200, finished()),
    'POST optimizations/job-1/cancel': () => reply(200, job('cancelled', { errorCode: 'CANCELLED', message: 'Optimization cancelled.' })),
  };
  // Anything outside the owner API, such as a legacy or localhost service, throws here.
  global.fetch = jest.fn(async (url, options = {}) => {
    const handler = url.startsWith(API) && handlers[`${options.method || 'GET'} ${url.slice(API.length)}`];
    if (!handler) throw new Error('Unexpected request ' + url);
    return handler(options);
  });
});
afterEach(() => { delete global.fetch; jest.useRealTimers(); });

const flush = (ms = 0) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
const calls = key => global.fetch.mock.calls.filter(([url, options]) => `${options?.method || 'GET'} ${url.slice(API.length)}` === key);
async function open(session = owner) {
  const view = render(<Provider store={store}><HostedRoutes /></Provider>);
  act(() => notify('SIGNED_IN', session));
  await flush();
  fireEvent.click(screen.getByText('Optimized Predictions'));
  return view;
}
const optimize = async () => {
  fireEvent.click(screen.getAllByText('Optimize Team').pop());
  await flush();
};

test('My Team button submits the current settings and shows the full result', async () => {
  render(<Provider store={store}><HostedRoutes /></Provider>);
  act(() => notify('SIGNED_IN', owner));
  await flush();
  fireEvent.click(screen.getAllByText('Optimize Team')[0]);
  await flush();
  expect(screen.getByText('Queued for optimization…')).toBeVisible();
  const [[, options]] = calls('POST optimizations');
  expect(JSON.parse(options.body)).toEqual({ mode: 'LINEUP', formation: 'AUTO', season: '2030', gameweek: null,
    predictionVersion: 'model-1', squadRevision: 4 });
  expect(options.headers['Idempotency-Key']).toMatch(/^[0-9a-f]{32}$/);
  expect(options.headers.Authorization).toBe('Bearer test-token');
  await flush(1000);
  expect(screen.getByText('44.0 pts')).toBeVisible();
  expect(screen.getByText('40.0 pts')).toBeVisible();
  expect(screen.getByText('+4.0 pts')).toBeVisible();
  expect(screen.getByText('Captain: Player 2')).toBeVisible();
  expect(screen.getByText('Vice-Captain: Player 3')).toBeVisible();
  expect(screen.getByText('Player 2 (C)')).toBeVisible();
  expect(screen.getByText('£0.5M')).toBeVisible();
  expect(screen.getByText('-£2.6M')).toBeVisible();
  expect(screen.getByText(/Sales use listed prices/)).toBeVisible();
  expect(screen.getByText(/Result snapshot.*gameweek not recorded/)).toHaveTextContent('publish time not recorded');
  const [xi, bench] = screen.getAllByRole('table').filter(table => table.classList.contains('lineup-table'));
  expect(within(xi).getAllByRole('row')).toHaveLength(12);
  expect(within(xi).getAllByRole('row')[1]).toHaveTextContent('0.0');
  expect(within(bench).getAllByRole('row').slice(1).map(row => row.cells[0].textContent))
    .toEqual(['Player 12', 'Player 13', 'Player 14', 'Player 15']);
  expect(within(bench).getAllByRole('row')[4].cells[3]).toHaveTextContent('-');
  await flush(60000);
  expect(calls('GET optimizations/job-1')).toHaveLength(1);
});

test('transfers need a bank balance unless the saved squad has one', async () => {
  await open();
  fireEvent.change(screen.getByLabelText('Goal:'), { target: { value: 'TRANSFERS' } });
  await optimize();
  expect(screen.getByRole('alert')).toHaveTextContent('Enter your bank balance');
  expect(calls('POST optimizations')).toHaveLength(0);
  fireEvent.change(screen.getByLabelText('In the Bank (M):'), { target: { value: '1.3' } });
  fireEvent.change(screen.getByLabelText('Free Transfers:'), { target: { value: '2' } });
  await optimize();
  expect(JSON.parse(calls('POST optimizations')[0][1].body)).toMatchObject({ mode: 'TRANSFERS', maxTransfers: 2, bankTenths: 13 });
});

test('a saved bank is offered and a new squad sends its budget in tenths', async () => {
  handlers['GET optimizations'] = () => reply(200, { ...context, bankTenths: 15 });
  await open();
  expect(screen.getByLabelText('In the Bank (M):')).toHaveValue(1.5);
  fireEvent.change(screen.getByLabelText('Goal:'), { target: { value: 'NEW_SQUAD' } });
  fireEvent.change(screen.getByLabelText('Budget (M):'), { target: { value: '99.9' } });
  await optimize();
  expect(JSON.parse(calls('POST optimizations')[0][1].body)).toMatchObject({ mode: 'NEW_SQUAD', budgetTenths: 999 });
});

test('a lineup is not compared with itself when the current one is unknown', async () => {
  const lineup = finished();
  Object.assign(lineup.result, { mode: 'LINEUP', transfers: [], budget: undefined,
    comparison: { currentLineupPoints: null, currentSquadBestPoints: 44 } });
  handlers['GET optimizations'] = () => reply(200, { ...context, latestJob: lineup });
  await open();
  expect(screen.getByText('44.0 pts')).toBeVisible();
  expect(screen.queryByText('Change:')).toBeNull();
  expect(screen.getByText(/current lineup is not saved/)).toBeVisible();
});

test('a reload resumes the running job without submitting again', async () => {
  handlers['GET optimizations'] = () => reply(200, { ...context, latestJob: job('running') });
  await open();
  expect(screen.getByText('Calculating your lineup…')).toBeVisible();
  await flush(1000);
  expect(screen.getByText('44.0 pts')).toBeVisible();
  expect(calls('POST optimizations')).toHaveLength(0);
});

test('polling survives a restart and uses a renewed token', async () => {
  handlers['GET optimizations/job-1'] = () => reply(502, null);
  await open();
  await optimize();
  await flush(1000);
  expect(screen.getByText('Reconnecting to the server…')).toBeVisible();
  act(() => notify('TOKEN_REFRESHED', { ...owner, access_token: 'renewed-test-token' }));
  handlers['GET optimizations/job-1'] = () => reply(200, finished());
  await flush(1000);
  expect(screen.getByText('44.0 pts')).toBeVisible();
  expect(calls('GET optimizations/job-1').pop()[1].headers.Authorization).toBe('Bearer renewed-test-token');
  expect(calls('POST optimizations')).toHaveLength(1);
});

test('cancel stops polling and offers another run', async () => {
  handlers['GET optimizations/job-1'] = () => reply(200, job('running'));
  await open();
  await optimize();
  fireEvent.click(screen.getByText('Cancel'));
  await flush();
  expect(screen.getByRole('alert')).toHaveTextContent('Optimization cancelled.');
  const polls = calls('GET optimizations/job-1').length;
  await flush(30000);
  expect(calls('GET optimizations/job-1')).toHaveLength(polls);
  fireEvent.click(screen.getByText('Try again'));
  await flush();
  const keys = calls('POST optimizations').map(([, options]) => options.headers['Idempotency-Key']);
  expect(new Set(keys).size).toBe(2);
});

test('an unconfirmed submission is retried with the same key', async () => {
  handlers['POST optimizations'] = () => { throw new TypeError('offline'); };
  await open();
  await optimize();
  expect(screen.getByRole('alert')).toHaveTextContent('did not confirm');
  handlers['POST optimizations'] = () => reply(202, job('queued'));
  fireEvent.click(screen.getByText('Retry'));
  await flush();
  const keys = calls('POST optimizations').map(([, options]) => options.headers['Idempotency-Key']);
  expect(keys).toHaveLength(2);
  expect(keys[0]).toBe(keys[1]);
});

test('polling pauses after two minutes and can resume', async () => {
  handlers['GET optimizations/job-1'] = () => reply(200, job('running'));
  await open();
  await optimize();
  await flush(130000);
  expect(screen.getByText(/Still working after two minutes/)).toBeVisible();
  const polls = calls('GET optimizations/job-1').length;
  expect(polls).toBeLessThan(45);
  await flush(60000);
  expect(calls('GET optimizations/job-1')).toHaveLength(polls);
  handlers['GET optimizations/job-1'] = () => reply(200, finished());
  fireEvent.click(screen.getByText('Check again'));
  await flush(1000);
  expect(screen.getByText('44.0 pts')).toBeVisible();
});

test.each([
  ['signing out', async () => { await act(async () => fireEvent.click(screen.getByText('Sign out'))); }],
  ['another account', async () => { act(() => notify('SIGNED_IN', { user: { id: 'two' }, access_token: 'other' })); }],
])('%s clears the result and stops polling', async (_, leave) => {
  handlers['GET optimizations/job-1'] = () => reply(200, job('running'));
  await open();
  await optimize();
  await flush(1000);
  handlers['GET squad'] = () => reply(403, null);
  await leave();
  const polls = calls('GET optimizations/job-1').length;
  await flush(60000);
  expect(calls('GET optimizations/job-1')).toHaveLength(polls);
  expect(screen.queryByText('Calculating your lineup…')).toBeNull();
  expect(screen.queryByText('Optimization Settings')).toBeNull();
});

const reloadSquad = async () => {
  fireEvent.click(screen.getByText('My Team'));
  fireEvent.click(screen.getByText('Reload saved squad'));
  await flush();
  fireEvent.click(screen.getByText('Optimized Predictions'));
};

test('a new squad brings its own bank and waits for fresh inputs', async () => {
  handlers['GET optimizations'] = () => reply(200, { ...context, bankTenths: 15 });
  await open();
  let release;
  handlers['GET optimizations'] = () => new Promise(resolve => {
    release = () => resolve(reply(200, { ...context, squadRevision: 5, bankTenths: 3 }));
  });
  await reloadSquad();
  expect(screen.getByText('Loading...')).toBeDisabled();
  await act(async () => release());
  await optimize();
  expect(calls('POST optimizations')).toHaveLength(1);
  expect(JSON.parse(calls('POST optimizations')[0][1].body)).toMatchObject({ squadRevision: 5, bankTenths: 3 });
});

test('reloading the squad during a submission does not lock the page', async () => {
  handlers['POST optimizations'] = () => new Promise(() => {});
  await open();
  await optimize();
  expect(screen.getByText('Submitting request…')).toBeVisible();
  handlers['GET optimizations'] = () => reply(200, { ...context, latestJob: job('running') });
  await reloadSquad();
  expect(screen.getByText('Calculating your lineup…')).toBeVisible();
  await flush(1000);
  expect(screen.getByText('44.0 pts')).toBeVisible();
  expect(screen.getAllByText('Optimize Team').pop()).toBeEnabled();
});

test('a finished job clears the two minute message', async () => {
  handlers['GET optimizations/job-1'] = () => reply(200, job('running'));
  await open();
  await optimize();
  await flush(130000);
  handlers['GET optimizations'] = () => reply(200, { ...context, latestJob: finished() });
  await reloadSquad();
  expect(screen.getByText('44.0 pts')).toBeVisible();
  expect(screen.queryByText(/Still working after two minutes/)).toBeNull();
});

test('polling waits for a renewed session before giving up', async () => {
  handlers['GET optimizations/job-1'] = ({ headers }) =>
    headers.Authorization === 'Bearer test-token' ? reply(401, null) : reply(200, finished());
  await open();
  await optimize();
  await flush(3000);
  act(() => notify('TOKEN_REFRESHED', { ...owner, access_token: 'renewed-test-token' }));
  await flush(1000);
  expect(screen.getByText('44.0 pts')).toBeVisible();
  handlers['GET optimizations/job-1'] = () => reply(401, null);
  await optimize();
  await flush(25000);
  expect(screen.getByRole('alert')).toHaveTextContent('Session expired');
  const polls = calls('GET optimizations/job-1').length;
  await flush(30000);
  expect(calls('GET optimizations/job-1')).toHaveLength(polls);
});

test('stale inputs reload the context and explain what happened', async () => {
  handlers['POST optimizations'] = () => reply(409, { code: 'SQUAD_CHANGED', message: 'Your squad changed. Review it and try again.' });
  await open();
  await optimize();
  expect(screen.getByRole('alert')).toHaveTextContent('Your squad changed');
  expect(calls('GET optimizations')).toHaveLength(2);
});

test('an older result is marked outdated', async () => {
  handlers['GET optimizations'] = () => reply(200, { ...context, squadRevision: 5, latestJob: finished() });
  await open();
  expect(screen.getByRole('note')).toHaveTextContent('Optimize again');
});

test('failure, denial and malformed results never show a lineup', async () => {
  handlers['GET optimizations/job-1'] = () => reply(200, job('failed', { errorCode: 'INFEASIBLE', message: 'No valid squad fits these limits.' }));
  await open();
  await optimize();
  await flush(1000);
  expect(screen.getByRole('alert')).toHaveTextContent('No valid squad fits');
  const broken = finished();
  broken.result.startingXi.pop();
  handlers['GET optimizations/job-1'] = () => reply(200, broken);
  fireEvent.click(screen.getByText('Try again'));
  await flush(1000);
  expect(screen.getByRole('alert')).toHaveTextContent('Unexpected optimization response');
  handlers['POST optimizations'] = () => reply(401, null);
  await optimize();
  expect(screen.getByRole('alert')).toHaveTextContent('Session expired');
  expect(screen.queryByText('AI Optimization Results')).toBeNull();
});

test('an unavailable service can be retried', async () => {
  handlers['GET optimizations'] = () => reply(503, { code: 'QUEUE_UNAVAILABLE', message: 'Optimization is unavailable right now.' });
  await open();
  expect(screen.getByRole('alert')).toHaveTextContent('unavailable');
  handlers['GET optimizations'] = () => reply(200, context);
  fireEvent.click(screen.getByText('Retry'));
  await flush();
  expect(screen.getByText('Optimization Settings')).toBeVisible();
});

test('unknown publication stays explicit before submitting', async () => {
  await open();
  expect(screen.getByText(/Prediction freshness is unknown/)).toBeVisible();
});

test('current deadline is UTC and expires independently of a retained result', async () => {
  jest.setSystemTime(new Date('2030-01-02T11:59:59Z'));
  handlers['GET optimizations'] = () => reply(200, {
    ...context, gameweek: 19, publishedAt: '2030-01-02T11:00:00+01:00',
    forecastDeadline: '2030-01-02T12:00:00Z',
    latestJob: finished({ gameweek: 18, predictionsPublishedAt: '2030-01-01T10:00:00Z' }),
  });
  await open();
  expect(screen.getByText(/Current predictions/)).toHaveTextContent('Gameweek 19 · published 2030-01-02 10:00 UTC');
  expect(screen.getByText(/Result snapshot/)).toHaveTextContent('Gameweek 18');
  expect(screen.getByText(/Forecast deadline 2030/)).toBeVisible();
  await flush(1000);
  expect(screen.getByText(/forecast deadline has passed/)).toBeVisible();
});

test('a missed refresh warns even before the next deadline', async () => {
  jest.setSystemTime(new Date('2030-01-02T11:00:00Z'));
  handlers['GET optimizations'] = () => reply(200, {
    ...context, gameweek: 19, publishedAt: '2030-01-01T11:00:00Z', forecastDeadline: '2030-01-03T11:00:00Z',
  });
  await open();
  expect(screen.getByText(/at least 24 hours old/)).toBeVisible();
});

test('rechecks listed-price affordability without submitting or rewriting the snapshot', async () => {
  const latestJob = finished();
  const byPlayer = { 2: 60, 3: 56, 98: 50, 99: 50 };
  handlers['GET optimizations'] = () => reply(200, {
    ...context, latestJob, livePrices: { checked: new Date().toISOString(), byPlayer: { ...byPlayer } },
  });
  await open();
  expect(screen.getByText(/Over budget by £0.1m/)).toBeTruthy();
  byPlayer[2] = 59;
  fireEvent.click(screen.getByText('Recheck latest prices'));
  await flush();
  expect(screen.getByText(/Estimated balance at listed prices: £0.0m/)).toBeTruthy();
  expect(screen.getByText(/Player 2 £5.2m → £5.9m/)).toBeTruthy();
  expect(calls('POST optimizations')).toHaveLength(0);
  expect(latestJob.result.budget.remainingTenths).toBe(10);
  await flush(7200000);
  expect(screen.getByText(/Prices are missing or stale/)).toBeTruthy();
});

function optimalJob() {
  const built = finished({ gameweek: 20, request: { mode: 'NEW_SQUAD', formation: 'AUTO', budgetTenths: 1000 } });
  built.result.mode = 'NEW_SQUAD';
  built.result.transfers = [];
  built.result.startingXi[0].position = 'GK';
  return built;
}

test('direct Optimal Team opens a fresh £100m solve, switches view and reuses the result', async () => {
  history.replaceState(null, '', '/team?view=optimal');
  auth.onAuthStateChange.mockImplementationOnce(callback => {
    callback('INITIAL_SESSION', owner);
    return { data: { subscription: { unsubscribe: jest.fn() } } };
  });
  handlers['GET optimizations'] = () => reply(200, { ...context, gameweek: 20 });
  handlers['GET optimizations/job-1'] = () => reply(200, optimalJob());
  render(<Provider store={store}><HostedRoutes /></Provider>);
  await flush();
  expect(calls('POST optimizations')).toHaveLength(1);
  expect(JSON.parse(calls('POST optimizations')[0][1].body)).toEqual({
    mode: 'NEW_SQUAD', formation: 'AUTO', budgetTenths: 1000,
    squadRevision: 4, season: '2030', gameweek: 20, predictionVersion: 'model-1',
  });
  await flush(1000);
  const pitch = within(screen.getByRole('region', { name: 'Optimal squad' }));
  expect(pitch.getByText('44.0')).toBeVisible();
  expect(pitch.getByText('C')).toBeVisible();
  expect(pitch.getByText('VC')).toBeVisible();
  fireEvent.click(pitch.getByText('Player 2'));
  expect(pitch.getByText(/Player 2 · Fixture FC · £5.2m/)).toBeVisible();
  fireEvent.click(pitch.getByText('Show list'));
  expect(pitch.getAllByRole('row')).toHaveLength(16);
  fireEvent.click(screen.getByText('My Team'));
  fireEvent.click(screen.getByRole('button', { name: 'Optimal Team' }));
  expect(calls('POST optimizations')).toHaveLength(1);
  expect(calls('POST squad')).toHaveLength(0);
});

test('Optimal Team reopens a matching job but rejects a fixed formation', async () => {
  const latest = optimalJob();
  handlers['GET optimizations'] = () => reply(200, { ...context, gameweek: 20, latestJob: latest });
  await open();
  fireEvent.click(screen.getByRole('button', { name: 'Optimal Team' }));
  expect(screen.getByText('Show list')).toBeVisible();
  expect(calls('POST optimizations')).toHaveLength(0);
  latest.request.formation = '4-4-2';
  await reloadSquad();
  fireEvent.click(screen.getByRole('button', { name: 'Optimal Team' }));
  await flush();
  expect(calls('POST optimizations')).toHaveLength(1);
  expect(screen.queryByText('Show list')).toBeNull();
});

test('unconfirmed gameweek never triggers an Optimal Team solve', async () => {
  await open();
  fireEvent.click(screen.getByRole('button', { name: 'Optimal Team' }));
  expect(screen.getByText(/Waiting for a forecast/)).toBeVisible();
  expect(calls('POST optimizations')).toHaveLength(0);
});
