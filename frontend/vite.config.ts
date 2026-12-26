import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

const fromRoot = (rel: string) => decodeURIComponent(new URL(rel, import.meta.url).pathname).replace(/^\/(\w:)/, '$1')

export default defineConfig(({ mode }) => {
  const api = loadEnv(mode, '.', 'HUB_DEV_').HUB_DEV_API_URL || 'http://127.0.0.1:8090'
  return {
    resolve: {
      alias: {
        react: fromRoot('./node_modules/react'),
        'react-dom': fromRoot('./node_modules/react-dom'),
        'lucide-react': fromRoot('./node_modules/lucide-react'),
      },
      dedupe: ['react', 'react-dom', 'lucide-react'],
    },
    plugins: [react(), tailwindcss()],
    build: {
      rolldownOptions: {
        output: {
          codeSplitting: {
            groups: [
              { name: 'charts', test: /node_modules[\\/]recharts[\\/]/ },
              { name: 'ux', test: /node_modules[\\/](cmdk|vaul|sonner|lucide-react)[\\/]/ },
              { name: 'i18n-catalog', test: /shared[\\/]generated[\\/]enMedicalCatalog/ },
            ],
          },
        },
      },
    },
    server: {
      fs: { allow: ['.', '../shared'] },
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': {
          target: api,
          changeOrigin: true,
          rewrite: (path: string) => path.replace(/^\/api/, ''),
        },
      },
    },
  }
})
