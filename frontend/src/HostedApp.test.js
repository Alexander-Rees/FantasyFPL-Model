import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import HostedRoutes from './HostedApp';
import { Provider } from 'react-redux';
import store from './store';
import { auth } from './hostedClient';

jest.mock('./hostedClient', () => ({
  apiOrigin: 'https://api.example.org',
  auth: { onAuthStateChange: jest.fn(), signOut: jest.fn(), signInWithPassword: jest.fn() }
}));
const HostedApp = () => <Provider store={store}><HostedRoutes /></Provider>;
let notify;
const owner = { user: { id: 'one' }, access_token: 'test-token' };
beforeEach(() => {
  jest.clearAllMocks();
  history.replaceState(null, '', '/team');
  auth.onAuthStateChange.mockImplementation(callback => {
    notify = callback;
    callback('INITIAL_SESSION', null);
    return { data: { subscription: { unsubscribe: jest.fn() } } };
  });
  global.fetch = jest.fn();
});
afterEach(() => { delete global.fetch; jest.useRealTimers(); });

test('team deep link loads only after sign-in and clears on logout', async () => {
  global.fetch.mockResolvedValue({ ok: true, json: async () => ({ players: [{ id: 1, name: 'Fixture' }] }) });
  auth.signOut.mockResolvedValue({ error: null });
  render(<HostedApp />);
  expect(screen.getByText('Owner sign-in')).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
  act(() => notify('SIGNED_IN', owner));
  expect(await screen.findByText('Fixture')).toBeVisible();
  expect(fetch).toHaveBeenCalledWith('https://api.example.org/api/v1/me/squad',
    expect.objectContaining({ headers: { Authorization: 'Bearer test-token' } }));
  await act(async () => fireEvent.click(screen.getByText('Sign out')));
  expect(screen.queryByText('Fixture')).toBeNull();
  expect(auth.signOut).toHaveBeenCalled();
});

test('cancel aborts a pending read and retry distinguishes denied access', async () => {
  global.fetch.mockReturnValueOnce(new Promise(() => {})).mockResolvedValueOnce({ status: 403 });
  render(<HostedApp />);
  act(() => notify('SIGNED_IN', owner));
  fireEvent.click(screen.getByText('Cancel'));
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  fireEvent.click(screen.getByText('Retry'));
  expect(await screen.findByText(/not linked/)).toBeVisible();
});

test('a cold wake stops after 90 seconds without losing the session', async () => {
  jest.useFakeTimers();
  global.fetch.mockRejectedValue(new Error('offline'));
  render(<HostedApp />);
  await act(async () => notify('INITIAL_SESSION', owner));
  await act(async () => jest.advanceTimersByTimeAsync(90000));
  expect(screen.getByText(/90 seconds/)).toBeVisible();
  expect(screen.getByText('Sign out')).toBeVisible();
  expect(fetch.mock.calls.length).toBeLessThan(12);
});

test('recovery callbacks do not fetch the squad', () => {
  render(<HostedApp />);
  act(() => notify('PASSWORD_RECOVERY', owner));
  expect(screen.getByText('Save password')).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

test('original table shows 15 picks without inventing metadata', async () => {
  const players = Array.from({ length: 15 }, (_, i) => ({ id: i + 1, name: `Player ${i + 1}`, position: 'MID', team: 'Fixture FC' }));
  fetch.mockResolvedValue({ ok: true, json: async () => ({ players }) });
  render(<HostedApp />);
  act(() => notify('SIGNED_IN', owner));
  expect(await screen.findByText(/15 saved picks/)).toBeVisible();
  expect(screen.getAllByRole('row')).toHaveLength(16);
  expect(screen.getAllByRole('columnheader').map(el => el.textContent)).toEqual(['Name', 'Position', 'Team']);
  expect(screen.getByText(/Optimized Predictions/)).toBeDisabled();
  expect(screen.queryByText('Import Team')).toBeNull();
});

test.each([[401, /Session expired/], [403, /not linked/], [404, /Squad unavailable/]])(
  'HTTP %s fails without retrying', async (status, message) => {
    fetch.mockResolvedValue({ status });
    render(<HostedApp />);
    act(() => notify('SIGNED_IN', owner));
    expect(await screen.findByText(message)).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(1);
  }
);

test('empty squad refresh uses renewed bearer', async () => {
  fetch.mockResolvedValue({ ok: true, json: async () => ({ players: [] }) });
  render(<HostedApp />);
  act(() => notify('SIGNED_IN', owner));
  expect(await screen.findByText(/No saved picks yet/)).toBeVisible();
  act(() => notify('TOKEN_REFRESHED', { ...owner, access_token: 'renewed-test-token' }));
  fireEvent.click(screen.getByText('Reload saved squad'));
  expect(await screen.findByText(/No saved picks yet/)).toBeVisible();
  expect(fetch).toHaveBeenLastCalledWith(expect.any(String), expect.objectContaining({
    headers: { Authorization: 'Bearer renewed-test-token' }
  }));
});

test('auth identity changes immediately discard the previous squad', async () => {
  fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ players: [{ id: 1, name: 'Private pick' }] }) })
    .mockReturnValueOnce(new Promise(() => {}));
  render(<HostedApp />);
  act(() => notify('SIGNED_IN', owner));
  expect(await screen.findByText('Private pick')).toBeVisible();
  act(() => notify('TOKEN_REFRESHED', { ...owner, user: { id: 'two' } }));
  expect(screen.queryByText('Private pick')).toBeNull();
  expect(screen.getByText('Cancel')).toBeVisible();
});

test('recovery sends reset and updates password through Supabase only', async () => {
  auth.resetPasswordForEmail = jest.fn().mockResolvedValue({ error: null });
  auth.updateUser = jest.fn().mockResolvedValue({ error: null });
  fetch.mockReturnValue(new Promise(() => {}));
  render(<HostedApp />);
  fireEvent.change(screen.getByLabelText('Email Address'), { target: { value: 'owner@example.org' } });
  await act(async () => fireEvent.click(screen.getByText('Reset password')));
  expect(auth.resetPasswordForEmail).toHaveBeenCalledWith('owner@example.org', { redirectTo: 'http://localhost/auth/recovery' });
  act(() => notify('PASSWORD_RECOVERY', owner));
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'fixture-password' } });
  await act(async () => fireEvent.click(screen.getByText('Save password')));
  expect(auth.updateUser).toHaveBeenCalledWith({ password: 'fixture-password' });
});

test('sign-out failure hides picks and permits retry', async () => {
  fetch.mockResolvedValue({ ok: true, json: async () => ({ players: [{ id: 1, name: 'Private pick' }] }) });
  auth.signOut.mockResolvedValueOnce({ error: new Error('offline') }).mockResolvedValueOnce({ error: null });
  render(<HostedApp />);
  act(() => notify('SIGNED_IN', owner));
  expect(await screen.findByText('Private pick')).toBeVisible();
  await act(async () => fireEvent.click(screen.getByText('Sign out')));
  expect(screen.queryByText('Private pick')).toBeNull();
  expect(screen.getByRole('alert')).toHaveTextContent('Sign-out failed');
  await act(async () => fireEvent.click(screen.getByText('Sign out')));
  expect(screen.queryByRole('alert')).toBeNull();
});

test('dashboard navigation does not re-subscribe or call legacy services', async () => {
  fetch.mockResolvedValue({ ok: true, json: async () => ({ players: [] }) });
  render(<HostedApp />);
  act(() => notify('SIGNED_IN', owner));
  await screen.findByText(/No saved picks yet/);
  fireEvent.click(screen.getByText('Dashboard'));
  expect(screen.getByRole('heading', { name: 'FPL AI Optimizer' })).toBeVisible();
  expect(screen.queryByText('Sign Up')).toBeNull();
  act(() => notify('SIGNED_IN', owner));
  expect(location.pathname).toBe('/dashboard');
  expect(screen.getByText('Sign out')).toBeVisible();
  fireEvent.click(screen.getByText('Manage My Team'));
  expect(await screen.findByText(/No saved picks yet/)).toBeVisible();
  expect(auth.onAuthStateChange).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls.every(([url]) => url.endsWith('/api/v1/me/squad'))).toBe(true);
});

test('malformed squad is rejected without rendering partial data', async () => {
  fetch.mockResolvedValue({ ok: true, json: async () => ({ players: [null] }) });
  render(<HostedApp />);
  act(() => notify('SIGNED_IN', owner));
  expect(await screen.findByText('Unexpected squad response.')).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
});

test('late session events cannot restore picks after failed sign-out', async () => {
  fetch.mockResolvedValue({ ok: true, json: async () => ({ players: [] }) });
  auth.signOut.mockResolvedValueOnce({ error: new Error('offline') });
  render(<HostedApp />);
  act(() => notify('SIGNED_IN', owner));
  await screen.findByText(/No saved picks yet/);
  await act(async () => fireEvent.click(screen.getByText('Sign out')));
  const requests = fetch.mock.calls.length;
  act(() => notify('TOKEN_REFRESHED', owner));
  expect(screen.queryByRole('table')).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(requests);
});

test('owner can preview a published gameweek without changing saved picks', async () => {
  const players = Array.from({length: 15}, (_, i) => ({id: i+1, slot: i+1, name: 'Pick '+(i+1),
    position: 'MID', team: 'FC', captain: i===0, viceCaptain: i===1}));
  fetch.mockResolvedValueOnce({ok:true,json:async()=>({players:[],previewEnabled:true})})
    .mockResolvedValueOnce({ok:true,json:async()=>({players,gameweek:12,bank:1.5})})
    .mockResolvedValueOnce({status:403});
  render(<HostedApp />);
  act(() => notify('SIGNED_IN',owner));
  fireEvent.change(await screen.findByLabelText('FPL entry ID'),{target:{value:'123'}});
  fireEvent.click(screen.getByText('Preview picks'));
  expect(await screen.findByText('Pick 1 (C)')).toBeVisible();
  expect(screen.getByText('Pick 2 (VC)')).toBeVisible();
  expect(screen.getByText(/Gameweek 12/)).toBeVisible();
  expect(screen.getByText(/No saved picks/)).toBeVisible();
  expect(fetch.mock.calls[1][0]).toBe('https://api.example.org/api/v1/me/squad/preview');
  expect(fetch.mock.calls[1][1].headers).toEqual({Authorization:'Bearer test-token','X-FPL-Entry-ID':'123'});
  fireEvent.click(screen.getByText('Preview picks'));
  expect(await screen.findByText(/Preview access denied/)).toBeVisible();
  expect(screen.queryByText('Pick 1 (C)')).toBeNull();
});

test('saving requires explicit confirmation and reloads the committed picks', async () => {
  const players = Array.from({length: 15}, (_, i) => ({id: i+1, slot: i+1, name: 'New '+(i+1),
    position: 'MID', team: 'FC'}));
  fetch.mockResolvedValueOnce({ok:true,json:async()=>({players:[],previewEnabled:true})})
    .mockResolvedValueOnce({ok:true,headers:new Headers({'X-Squad-Confirmation':'fixture-confirm'}),
      json:async()=>({players,gameweek:12,bank:1.5})})
    .mockResolvedValueOnce({status:204})
    .mockResolvedValueOnce({ok:true,json:async()=>({players,previewEnabled:true})});
  render(<HostedApp />);
  act(() => notify('SIGNED_IN',owner));
  fireEvent.change(await screen.findByLabelText('FPL entry ID'),{target:{value:'123'}});
  fireEvent.click(screen.getByText('Preview picks'));
  const save = await screen.findByText(/Replace saved squad/);
  expect(fetch).toHaveBeenCalledTimes(2);
  fireEvent.click(save);
  expect(await screen.findByText('Saved Gameweek 12 picks.')).toBeVisible();
  expect(fetch.mock.calls[2][1]).toMatchObject({method:'POST',headers:{'X-Squad-Confirmation':'fixture-confirm'}});
  expect(fetch.mock.calls[2][1].body).toBeUndefined();
  expect(screen.getByText('New 15')).toBeVisible();
});
