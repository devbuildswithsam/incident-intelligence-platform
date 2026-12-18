import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// Where the dev server forwards /api requests. Defaults to the backend you
// run locally with uvicorn. Docker Compose (OPS-7) overrides it, e.g.
// API_PROXY_TARGET=http://backend:8000. This is read by the Node dev server
// only and is never sent to the browser.
const apiProxyTarget = process.env.API_PROXY_TARGET || 'http://127.0.0.1:8000'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // The browser calls /api/... on the Vite dev server (same origin, so no
      // CORS), and Vite passes the request on to the backend.
      '/api': { target: apiProxyTarget, changeOrigin: true },
    },
  },
  test: {
    environment: 'jsdom', // a fake browser (DOM) for component tests
    setupFiles: ['./src/test/setup.ts'],
    restoreMocks: true, // undo vi.spyOn / vi.stubGlobal after each test
    unstubGlobals: true,
  },
})
