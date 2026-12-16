import {defineConfig, type Connect, type Plugin} from 'vite';
import react from '@vitejs/plugin-react';
import {htmlEnIngles} from './src/i18n/meta';

/** Genera en.html (la misma página con metadatos en inglés) y lo sirve en /en y /en/*, como Netlify. */
function paginaInglesa(): Plugin {
  const aIngles: Connect.NextHandleFunction = (req, _res, next) => {
    if (/^\/en(\/[^.]*)?(\?|$)/.test(req.url ?? '')) req.url = '/en.html';
    next();
  };
  return {
    name: 'marea-pagina-inglesa',
    enforce: 'post',
    generateBundle(_o, bundle) {
      const html = bundle['index.html'];
      if (html?.type !== 'asset') throw new Error('No se encontró index.html en el build');
      this.emitFile({type: 'asset', fileName: 'en.html', source: htmlEnIngles(String(html.source))});
    },
    configurePreviewServer(s) { s.middlewares.use(aIngles); },
  };
}

// La escena 3D (three) va en su propio trozo y se carga aparte del resto.
export default defineConfig({
  base: '/',
  plugins: [react(), paginaInglesa()],
  build: {chunkSizeWarningLimit: 700},
});
