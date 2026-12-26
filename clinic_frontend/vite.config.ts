import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'

const fromRoot = (rel: string) => decodeURIComponent(new URL(rel, import.meta.url).pathname).replace(/^\/(\w:)/, '$1')

export default defineConfig(({ mode }) => {
  const api = loadEnv(mode, '.', 'CLINIC_DEV_').CLINIC_DEV_BFF_URL || 'http://127.0.0.1:8091'
  return {
    resolve: {
      alias: {
        '@dental': fromRoot('../frontend/src/components/dental3d'),
        react: fromRoot('./node_modules/react'),
        'react-dom': fromRoot('./node_modules/react-dom'),
        'lucide-react': fromRoot('./node_modules/lucide-react'),
      },
      dedupe: ['three', 'react', 'react-dom', 'lucide-react'],
    },
    publicDir: '../frontend/public',
    plugins: [react(), tailwind()],
    build: {
      rolldownOptions: {
        output: {
          codeSplitting: {
            groups: [{ name: 'i18n-catalog', test: /shared[\\/]generated[\\/]enMedicalCatalog/ }],
          },
        },
      },
    },
    server: {
      fs: { allow: ['.', '../shared', '../frontend/src/components/dental3d', '../frontend/public'] },
      host: '127.0.0.1',
      port: 5174,
      strictPort: true,
      proxy: { '/api/staff': api, '/api/clinic': api, '/api/doctor': api, '/api/desk': api, '/api/pilot': api, '/api/imaging': api },
    },
  }
})
