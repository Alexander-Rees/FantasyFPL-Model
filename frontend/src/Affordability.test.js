import { reprice } from './components/hosted/Affordability';

test('prices all 15 players including the bench and rejects partial feeds', () => {
  const squad = Array.from({ length: 15 }, (_, id) => ({ id: id + 1, priceTenths: 50 }));
  const result = { mode: 'NEW_SQUAD', startingXi: squad.slice(0, 11), bench: squad.slice(11),
    budget: { limitTenths: 750 } };
  const prices = Object.fromEntries(squad.map(p => [p.id, 50]));
  prices[1] = 49;
  prices[15] = 51;
  expect(reprice(result, prices)).toEqual({ remaining: 0, changed: [squad[0], squad[14]] });
  delete prices[15];
  expect(reprice(result, prices)).toBeNull();
});
