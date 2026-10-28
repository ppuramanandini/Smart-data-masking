import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The SPA calls the API at /api/v1 on its OWN origin. In development (and `vite preview`) Vite forwards
// /api to the FastAPI backend, so the HttpOnly session cookie is first-party and no CORS is involved.
// Override the backend address with NISHJAY_API_URL if it is not http://127.0.0.1:8000.
const apiTarget = process.env.NISHJAY_API_URL || 'http://127.0.0.1:8000'
const proxy = { '/api': { target: apiTarget, changeOrigin: false, xfwd: false } }

export default defineConfig({
  plugins: [react()],
  server: { proxy },
  preview: { proxy },
})
