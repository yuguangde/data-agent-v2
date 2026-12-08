import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The dev server proxies API + SSE calls to the FastAPI backend (port 8000),
// so the browser only ever talks to a single origin.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/agent': { target: 'http://localhost:8000', changeOrigin: true },
      '/skills': { target: 'http://localhost:8000', changeOrigin: true },
      '/auth': { target: 'http://localhost:8000', changeOrigin: true },
      '/health': { target: 'http://localhost:8000', changeOrigin: true },
    },
  },
});
