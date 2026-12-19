import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Dev server proxies the API and WebSocket to the FastAPI backend (port 8000, or BACKEND_PORT).
const backend = process.env.BACKEND_PORT ?? '8000'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': `http://127.0.0.1:${backend}`,
      '/ws': { target: `ws://127.0.0.1:${backend}`, ws: true },
    },
  },
})
