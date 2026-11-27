import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  const backendUrl = env.VITE_BACKEND_URL || 'http://127.0.0.1:8002'
  return {
  plugins: [vue()],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  server: {
    port: 5174,
    proxy: {
      // Only the legacy API root is proxied; /research/:id is a Vue page.
      '^/research(?:\\?.*)?$': { target: backendUrl, changeOrigin: true },
      '/healthz': { target: backendUrl, changeOrigin: true },
      '/api': {
        target: backendUrl,
        changeOrigin: true,
      },
      '/memory': {
        target: backendUrl,
        changeOrigin: true,
      },
      '/sessions': {
        target: backendUrl,
        changeOrigin: true,
      },
    },
  },
  }
})
