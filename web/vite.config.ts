import basicSsl from '@vitejs/plugin-basic-ssl'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// `npm run dev:https` serves over HTTPS on the local network, because browsers only allow the
// microphone on https:// or localhost. The certificate is self-signed: accept the warning once.
export default defineConfig(({ mode }) => ({
  plugins: mode === 'https' ? [react(), basicSsl()] : [react()],
  server: {
    host: mode === 'https' ? true : undefined,
    // Same-origin in dev: the browser talks to /api/*, Vite forwards to FastAPI.
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        ws: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
  },
}))
