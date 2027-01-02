import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// dev：Vite 代理 /api → 后端（docs/m3-design.md §7.1）
// build：输出 frontend/dist，由 FastAPI 在生产态静态挂载
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      // SSE 需流式透传：Vite http-proxy 默认不缓冲，changeOrigin 保证 Host 正确
      '/api': { target: 'http://localhost:8000', changeOrigin: true },
    },
  },
  build: { outDir: 'dist', emptyOutDir: true },
})
