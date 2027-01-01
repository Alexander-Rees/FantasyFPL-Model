import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MarketView } from './components/hosted/LiveMarket';

jest.mock('./hostedClient', () => ({ apiOrigin: '' }));

test('shows stale prices, blanks, doubles and unassigned games without guessing missing signals', () => {
  const stamp = { checked: '2020-01-01', changed: '2020-01-01' };
  const market = { ...stamp, teams: { 1: 'AAA', 2: 'BBB', 3: 'CCC', 4: 'DDD' },
    players: [{ id: 1, name: 'Test', team: 1, price: 62, change: 1 }] };
  const fixtures = { ...stamp, deadlines: ['2099-01-01'], games: [
    { id: 1, home: 1, away: 2, week: 1 }, { id: 2, home: 3, away: 1, week: 1 },
    { id: 3, home: 4, away: 2, week: null }] };
  render(<MarketView snapshot={{ market, fixtures }} />);
  for (const text of [/£6.2m/, /Double/, /Blank/, /Postponed/, /FPL signal unknown/]) {
    expect(screen.getByText(text)).toBeTruthy();
  }
  expect(screen.getAllByText(/Stale/)).toHaveLength(2);
});

test('shows attributed double projections, zero, rating explanations and a temporary override', () => {
  const stamp = { checked: new Date().toISOString(), changed: new Date().toISOString() };
  const market = { ...stamp, teams: { 1: 'AAA', 2: 'BBB' },
    players: [{ id: 8, name: 'Test', team: 1, price: 62, change: 0 }] };
  const rating = { attack: 2, clean: 4, official: 3, venue: 1.05, rest: 0, opponentAttack: 1.2,
    opponentConcessions: 1, missing: [{ name: 'Keeper', side: 'defence', cover: 'Sub' }] };
  const fixtures = { ...stamp, deadlines: ['2099-01-01'], games: [
    { id: 2, home: 1, away: 2, week: 1 }, { id: 3, home: 2, away: 1, week: 1 }],
    difficulty: { basis: 'goals', matches: 12, ratings: { 2: [rating, null] } } };
  const minutes = { ...stamp, published: stamp.checked, week: 1, status: 'ok', covered: 2, eligible: 2,
    values: { 8: { 2: 0, 3: 82 } } };
  const { rerender } = render(<MarketView snapshot={{ market, fixtures, minutes }} />);
  expect(screen.getByText('Sideline Quant').href).toBe('https://sidelinequant.com/');
  expect(screen.getByText('ATK 2')).toBeTruthy();
  expect(screen.getByText(/Keeper out/)).toBeTruthy();
  expect(screen.getByText(/Expected minutes 0.0/)).toBeTruthy();
  fireEvent.change(screen.getAllByLabelText(/Scenario minutes/)[1], { target: { value: '60' } });
  expect(screen.getByText(/-22.0 vs projection/)).toBeTruthy();
  expect(minutes.values[8][3]).toBe(82);
  rerender(<MarketView snapshot={{ market, fixtures, minutes: { ...minutes, status: 'stale' } }} />);
  expect(screen.getByText(/82.0 \(stale\)/)).toBeTruthy();
});

test('separates live coverage from reconstructed season results', () => {
  const Performance = require('./components/hosted/Performance').default;
  const { rerender } = render(<Performance />);
  expect(screen.getByText(/No snapshot confirmed/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Season'), { target: { value: '2016-17' } });
  rerender(<Performance feed={{ week: 19, checked: '2027-01-01', deadline: '2027-01-02',
    forecastCount: 695, officialCount: 690 }} />);
  expect(screen.getByText(/695 model forecasts/)).toBeTruthy();
  expect(screen.getByLabelText('Season').value).toBe('2016-17');
  expect(screen.getByText(/Live accuracy is pending/)).toBeTruthy();
});
