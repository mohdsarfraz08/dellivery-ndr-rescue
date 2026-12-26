import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/kpis': 'http://127.0.0.1:8000',
      '/cases': 'http://127.0.0.1:8000',
      '/health': 'http://127.0.0.1:8000',
      '/webhook': 'http://127.0.0.1:8000',
      '/api': 'http://127.0.0.1:8000',
    },
  },
})
