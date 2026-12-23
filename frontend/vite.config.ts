import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The API runs on port 8000 unless scripts/start_demo.py was told to use another port.
const api = process.env.INDOFLOW_API_URL ?? 'http://127.0.0.1:8000'
const proxy = { '/api': api, '/health': api }

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: { proxy },
  preview: { proxy },
})
