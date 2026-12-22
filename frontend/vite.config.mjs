import { defineConfig, loadEnv, transformWithOxc } from 'vite';

// The hosted release ships the original App, routes and components. Only the modules
// that reach local services (origins, legacy auth, Flask news, the Python assistant) are
// replaced at build time, so the hosted bundle cannot contain those requests at all.
// Swaps apply to imports written inside src/ only, never to dependencies.
const srcDir = new URL('./src/', import.meta.url).pathname;
const relative = name => new RegExp(`^(?:\\.{1,2}/)+${name}(?:\\.js)?$`);
const hostedSwaps = [
  [relative('(?:routes/)?Routes'), 'HostedApp.jsx'],
  [relative('origins'), 'origins.hosted.js'],
  [relative('(?:actions/)?authActions'), 'actions/hostedAuthActions.js'],
  [relative('(?:components/)?RAGChat'), 'components/hosted/RAGChatUnavailable.js'],
  [relative('(?:components/)?News'), 'components/hosted/NewsUnavailable.js'],
];
const hostedSwap = () => ({
  name: 'hosted-swap',
  enforce: 'pre',
  resolveId(id, importer) {
    if (!importer || !importer.startsWith(srcDir)) return null;
    const swap = hostedSwaps.find(([pattern]) => pattern.test(id));
    return swap ? srcDir + swap[1] : null;
  },
});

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
    define: hosted ? { 'process.env.HOSTED_CONFIG': JSON.stringify(client) } : {
      'process.env.HOSTED_CONFIG': 'null',
      ...Object.fromEntries(['API_BASE_URL', 'FLASK_API_URL', 'LLM_API_URL'].map(
        key => [`process.env.REACT_APP_${key}`, JSON.stringify(env[`REACT_APP_${key}`] || '')]
      )),
    },
    optimizeDeps: { rolldownOptions: { moduleTypes: { '.js': 'jsx' } } },
    plugins: [...(hosted ? [hostedSwap()] : []), {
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
