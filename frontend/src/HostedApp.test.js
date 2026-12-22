import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import HostedApp from './HostedApp';
import { auth } from './hostedClient';

jest.mock('./hostedClient', () => ({
  apiOrigin: 'https://api.example.org',
  auth: { onAuthStateChange: jest.fn(), signOut: jest.fn(), signInWithPassword: jest.fn() }
}));
let notify;
const owner = { user: { id: 'one' }, access_token: 'test-token' };
beforeEach(() => {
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
