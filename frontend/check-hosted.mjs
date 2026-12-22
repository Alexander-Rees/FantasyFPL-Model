import assert from 'node:assert/strict';
import test from 'node:test';
import { build } from 'vite';
import config from './vite.config.mjs';

test('hosted builds reject missing, local and insecure API origins', () => {
  for (const endpoint of ['', 'http://api.example.org', 'https://localhost:8081', 'https://app.localhost', 'https://[::]', 'https://api.example.org/v1']) {
    process.env.REACT_APP_API_BASE_URL = endpoint;
    assert.throws(() => config({ mode: 'hosted' }), /HTTPS origin/);
  }
});

test('hosted bundle routes all browser requests to the configured API', async () => {
  process.env.REACT_APP_API_BASE_URL = 'https://api.example.org';
  process.env.REACT_APP_SUPABASE_URL = 'https://auth.example.org';
  process.env.REACT_APP_SUPABASE_PUBLISHABLE_KEY = 'sb_publishable_fixture';
  process.env.REACT_APP_LLM_API_URL = 'https://unused.example.org';
  const result = await build({ mode: 'hosted', logLevel: 'error', build: { write: false } });
  const js = result.output.filter(file => file.type === 'chunk').map(file => file.code).join('\n');
  assert.match(js, /FPL AI Optimizer/);
  assert.match(js, /team-table/);
  assert.equal(/api\/v1\/auth|team\/import|team\/optimize|userId=/.test(js), false, "Hosted bundle includes a legacy API request");
  assert.match(js, /https:\/\/api\.example\.org/);
  assert.doesNotMatch(js, /localhost:(8081|5001|5002)|unused\.example\.org/);
});

test('hosted config fails closed for privileged keys and previews', () => {
  process.env.REACT_APP_API_BASE_URL = 'https://api.example.org';
  process.env.REACT_APP_SUPABASE_URL = 'https://auth.example.org';
  process.env.REACT_APP_SUPABASE_PUBLISHABLE_KEY = 'sb_secret_fixture';
  assert.throws(() => config({ mode: 'hosted' }), /publishable/);
  process.env.VERCEL = '1';
  process.env.VERCEL_ENV = 'preview';
  assert.throws(() => config({ mode: 'hosted' }), /previews/);
});
