import { defineConfig, loadEnv, transformWithOxc } from 'vite';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'REACT_APP_');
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
