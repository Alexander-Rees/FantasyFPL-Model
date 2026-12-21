import { defineConfig, loadEnv, transformWithOxc } from 'vite';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'REACT_APP_');
  // Vercel deployments use a single HTTPS backend. Local Compose keeps separate services.
  if (process.env.VERCEL === '1' || mode === 'hosted') {
    const endpoint = env.REACT_APP_API_BASE_URL;
    const url = endpoint && new URL(endpoint);
    if (!url || url.protocol !== 'https:' || url.origin !== endpoint.replace(/\/$/, '') ||
        /^(localhost|127\.|\[::1\]|0\.0\.0\.0)/.test(url.hostname)) {
      throw new Error('Set REACT_APP_API_BASE_URL to the hosted HTTPS origin');
    }
    env.REACT_APP_FLASK_API_URL = url.origin;
    env.REACT_APP_LLM_API_URL = url.origin;
  }
  return {
    server: { port: 3000, strictPort: true },
    define: Object.fromEntries(['API_BASE_URL', 'FLASK_API_URL', 'LLM_API_URL'].map(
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
