import React from 'react';
import { render, screen } from '@testing-library/react';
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
