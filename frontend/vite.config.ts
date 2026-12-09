import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const apiTarget = process.env['API_PROXY_TARGET'] ?? 'http://127.0.0.1:8000'
// Preserve the browser Host for FastAPI's origin check.
const apiProxy = { target: apiTarget, changeOrigin: false }

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/auth': apiProxy,
      '/me': apiProxy,
      '/api/v1': apiProxy,
    },
  },
})
