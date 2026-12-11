import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'path'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
  server: {
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
  build: {
    outDir: 'dist',
    rolldownOptions: {
      output: {
        // Vite 8 (Rolldown) ya no acepta `manualChunks` en forma de objeto: los
        // grupos de `codeSplitting` hacen lo mismo. El de mayor prioridad gana.
        codeSplitting: {
          groups: [
            {
              name: 'vendor',
              priority: 20,
              test: /[\\/]node_modules[\\/](react|react-dom|scheduler|react-router|react-router-dom|cookie|set-cookie-parser|@tanstack[\\/](react-query|query-core)|axios|zustand)[\\/]/,
            },
            {
              // recharts 3 y sus dependencias (d3, redux toolkit, immer…) pesan
              // ~350 KB y sólo los usan Inicio, Análisis y Reportes: en su propio
              // chunk se comparten entre esas rutas y no viajan en el login.
              name: 'charts',
              priority: 10,
              test: /[\\/]node_modules[\\/](recharts|d3-[^\\/]+|victory-vendor|internmap|@reduxjs[\\/]toolkit|redux|redux-thunk|reselect|react-redux|immer|use-sync-external-store|decimal\.js-light|es-toolkit|eventemitter3|tiny-invariant|clsx|react-is)[\\/]/,
            },
          ],
        },
      },
    },
  },
})
