import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 백엔드 CORS 허용 출처가 5173 포트라서 고정한다.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true },
})
