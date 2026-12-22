import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { solusPwa } from './pwa/plugin.js'
export default defineConfig({
  plugins: [vue(), solusPwa()], base: '/solus/',
  build: { outDir: '../igor/app/static/solus', emptyOutDir: true },
  server: { proxy: { '/solus/api': 'http://127.0.0.1:8000' } },
})
