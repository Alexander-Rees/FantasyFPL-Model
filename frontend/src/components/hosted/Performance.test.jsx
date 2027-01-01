import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import Performance from './Performance';

test('limits reconstructed comparisons to evaluated seasons', () => {
  render(<Performance />);
  expect(screen.getByText(/3,946 of 6,252/)).toBeInTheDocument();
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '2024-25' } });
  expect(screen.getByText(/4,308 of 6,085/)).toBeInTheDocument();
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '2016-17' } });
  expect(screen.queryByText('Forest')).toBeNull();
  expect(screen.getByText(/Live accuracy is pending/)).toBeInTheDocument();
});
