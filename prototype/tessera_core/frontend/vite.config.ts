import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The UI calls /api/... on its own address; in development Vite forwards that to FastAPI.
// Set TESSERA_BACKEND if the backend is not on port 8000.
const backend = process.env.TESSERA_BACKEND ?? 'http://127.0.0.1:8000'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { proxy: { '/api': backend, '/openapi.json': backend } },
})
