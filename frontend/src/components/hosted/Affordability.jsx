import React, { useEffect, useState } from 'react';

// Only purchases and sales affect the bank. Retained players cancel out.
export function reprice(result, prices) {
  const transfers = result.mode === 'TRANSFERS';
  const purchases = transfers ? result.transfers.map(t => t.in) : [...result.startingXi, ...result.bench];
  const sales = transfers ? result.transfers.map(t => t.out) : [];
  const players = [...purchases, ...sales];
  const limit = transfers ? result.budget?.bankTenths : result.budget?.limitTenths;
  if (!Number.isSafeInteger(limit) || players.some(p => !Number.isSafeInteger(prices?.[p.id]) || prices[p.id] <= 0)) {
    return null;
  }
  const total = list => list.reduce((sum, p) => sum + prices[p.id], 0);
  return {
    remaining: limit + total(sales) - total(purchases),
    changed: players.filter(p => p.priceTenths !== prices[p.id]),
  };
}

const money = value => '£' + (value / 10).toFixed(1) + 'm';

export default function Affordability({ result, live, reload, busy }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60000);
    return () => clearInterval(timer);
  }, []);
  const checked = Date.parse(live?.checked);
  const age = Math.max(now, Date.now()) - checked;
  const recent = age >= 0 && age < 7200000;
  const estimate = recent && reprice(result, live.byPlayer);
  return <section aria-label="Live affordability">
    <strong>Live affordability</strong>
    {Number.isFinite(checked) && <p>Prices checked {new Date(checked).toLocaleString()}</p>}
    {!estimate ? <p>Cannot check affordability. Prices are missing or stale.</p> : <>
      {estimate.changed.length > 0 && <p>Prices changed since the forecast: {estimate.changed.map(p =>
        p.name + ' ' + money(p.priceTenths) + ' → ' + money(live.byPlayer[p.id])).join(', ')}</p>}
      {estimate.remaining < 0
        ? <p className="optimization-error" role="alert">Over budget by {money(-estimate.remaining)} at listed prices.</p>
        : <p>Estimated balance at listed prices: {money(estimate.remaining)}</p>}
      {result.mode === 'TRANSFERS' && <p>Confirm selling prices and your bank in FPL before transferring.</p>}
    </>}
    <button type="button" className="optimize-btn" disabled={busy} onClick={reload}>Recheck latest prices</button>
  </section>;
}
