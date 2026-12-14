import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';

// La escena 3D (three) va en su propio trozo y se carga aparte del resto.
export default defineConfig({
  base: '/',
  plugins: [react()],
  build: {chunkSizeWarningLimit: 700},
});
