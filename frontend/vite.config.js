import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  server: {
    host: true, // 双栈监听(同时接受 IPv4 127.0.0.1 与 IPv6 ::1)，根治 localhost→::1 的 IPv6 解析超时卡顿（2026-09-12 验证）
    port: 5173,
    // 协商缓存（no-cache + ETag）：未变更模块走 304，避免每次进页重下 90~120 个 ESM；
    // 文件变更仍由 ETag 校验后取新内容，保留「改了即生效」能力。
    headers: {
      'Cache-Control': 'no-cache, must-revalidate',
    },
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    // 拆分大依赖，避免单 chunk 体积告警；知识库/表格用到的 mermaid、xlsx 各自成块
    chunkSizeWarningLimit: 1500,
    rollupOptions: {
      output: {
        // 只锁定基础框架分组；mermaid/xlsx 等重依赖交给 Rollup 按动态 import 自动拆块，
        // 避免 manualChunks 把 __vitePreload 共享 helper 并入重依赖块、反逼入口首屏加载（2026-12-28 实测 672KB）
        manualChunks(id) {
          if (id.includes('node_modules/element-plus/') || id.includes('node_modules/@element-plus/')) {
            return 'element-plus'
          }
          if (
            id.includes('node_modules/vue/') ||
            id.includes('node_modules/vue-router/') ||
            id.includes('node_modules/pinia/')
          ) {
            return 'vue'
          }
        },
      },
    },
  },
})
