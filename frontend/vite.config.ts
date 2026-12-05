import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { execSync } from 'node:child_process'
import { defineConfig } from 'vite'

// The commit the UI was built from (shown in the footer next to the backend's, so a stale one is visible).
let commit = 'unknown'
try { commit = execSync('git rev-parse --short HEAD').toString().trim() } catch { /* no git */ }

// The UI calls /api/... on its own address; in development Vite forwards that to FastAPI.
// Set TESSERA_BACKEND if the backend is not on port 8000.
const backend = process.env.TESSERA_BACKEND ?? 'http://127.0.0.1:8000'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  define: { __UI_COMMIT__: JSON.stringify(commit) },
  server: { proxy: { '/api': backend, '/openapi.json': backend } },
})
