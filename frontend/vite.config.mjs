import { defineConfig, loadEnv, transformWithOxc } from 'vite';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'REACT_APP_');
  // Vercel deployments use a single HTTPS backend. Local Compose keeps separate services.
  const hosted = process.env.VERCEL === '1' || mode === 'hosted';
  const client = {};
  if (hosted) {
    if (process.env.VERCEL === '1' && process.env.VERCEL_ENV !== 'production') {
      throw new Error('Production credentials are disabled on previews');
    }
    for (const key of ['API_BASE_URL', 'SUPABASE_URL']) {
      const endpoint = env[`REACT_APP_${key}`];
      const url = endpoint && new URL(endpoint);
      if (!url || url.protocol !== 'https:' || url.origin !== endpoint.replace(/\/$/, '') ||
          !/^[a-z0-9.-]+\.[a-z]{2,}$/.test(url.hostname) || url.hostname.endsWith('.localhost')) {
        throw new Error(`Set REACT_APP_${key} to the hosted HTTPS origin`);
      }
      client[key] = url.origin;
    }
    const key = env.REACT_APP_SUPABASE_PUBLISHABLE_KEY;
    if (!/^sb_publishable_[a-zA-Z0-9_-]+$/.test(key || '')) throw new Error('Expected publishable key');
    client.SUPABASE_PUBLISHABLE_KEY = key;
  }
  return {
    server: { port: 3000, strictPort: true },
    resolve: hosted ? { alias: [{ find: /^\.\/App$/, replacement: new URL('./src/HostedApp.jsx', import.meta.url).pathname }] } : {},
    define: hosted ? { 'process.env.HOSTED_CONFIG': JSON.stringify(client) } : Object.fromEntries(['API_BASE_URL', 'FLASK_API_URL', 'LLM_API_URL'].map(
      key => [`process.env.REACT_APP_${key}`, JSON.stringify(env[`REACT_APP_${key}`] || '')]
    )),
    optimizeDeps: { rolldownOptions: { moduleTypes: { '.js': 'jsx' } } },
    plugins: [{
      name: 'jsx-in-js',
      enforce: 'pre',
      transform(code, id) {
        if (id.includes('/src/') && id.endsWith('.js') && !id.includes('/node_modules/')) {
          return transformWithOxc(code, id, { lang: 'jsx', jsx: { runtime: 'automatic' } });
        }
      },
    }],
  };
});
