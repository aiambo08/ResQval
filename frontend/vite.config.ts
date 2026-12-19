import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// En desarrollo, Vite sirve la sala en :5173 y reenvía la API al backend en :8000.
// En producción, FastAPI sirve el build (dist/) en el mismo origen: sin CORS.
const backend = process.env.RESQVAL_BACKEND_URL ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/api': backend,
      '/healthz': backend,
    },
  },
})
