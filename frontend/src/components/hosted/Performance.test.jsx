import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import Performance from './Performance';

test('shows season-specific windows, feature limits and team coverage', () => {
  render(<Performance />);
  expect(screen.getByText(/3,946 of 6,252/)).toBeInTheDocument();
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '2024-25' } });
  expect(screen.getByText(/4,308 of 6,085/)).toBeInTheDocument();
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '2016-17' } });
  expect(screen.getByText('Forest')).toBeInTheDocument();
  expect(screen.getByText(/Player positions are unavailable/)).toBeInTheDocument();
  expect(screen.queryByText('Team xG coverage')).toBeNull();
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '2019-20' } });
  expect(screen.getByText(/GW40–47/)).toBeInTheDocument();
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '2022-23' } });
  expect(screen.getByText(/416 of 760/)).toBeInTheDocument();
  expect(screen.getByText(/Expected goals and assists are excluded/)).toBeInTheDocument();
  expect(screen.getByText(/Live accuracy is pending/)).toBeInTheDocument();
});
