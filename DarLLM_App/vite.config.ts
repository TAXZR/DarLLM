import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { coreDevProxy } from './dev/coreProxy.ts'

export default defineConfig({
  plugins: [react(), coreDevProxy()],
  clearScreen: false,
  server: { port: 1420, strictPort: true, host: '127.0.0.1' },
  // The page of a phone runs in the browser part of its Android, which can be older.
  build: { target: process.env.TAURI_ENV_PLATFORM === 'android' ? 'chrome94' : 'es2022', outDir: 'dist' },
})
