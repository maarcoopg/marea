// Comprueba que el inglés está completo: diccionarios con la misma forma, datos traducidos y rutas bien separadas.
import assert from 'node:assert/strict';
import {readdirSync, readFileSync} from 'node:fs';
import {after, before, test} from 'node:test';
import {createServer, type ViteDevServer} from 'vite';

const datos = new URL('../public/data/', import.meta.url);
const json = (f: string) => JSON.parse(readFileSync(new URL(f, datos), 'utf8'));
let vite: ViteDevServer;
before(async () => {
  Object.assign(globalThis, {addEventListener: () => {}, location: {pathname: '/en'}});
  vite = await createServer({server: {middlewareMode: true, hmr: false, ws: false}, optimizeDeps: {noDiscovery: true}, appType: 'custom', logLevel: 'error'});
});
after(() => vite.close());

/** Rutas de todas las hojas de un diccionario, incluidas las de las listas. */
const hojas = (o: unknown, r = ''): string[] =>
  o && typeof o === 'object' ? Object.entries(o).flatMap(([k, v]) => hojas(v, `${r}/${k}`)) : [`${r}:${typeof o}`];

test('el inglés tiene las mismas claves y listas que el español, sin español suelto', async () => {
  const {es} = await vite.ssrLoadModule('/src/i18n/es.tsx');
  const {en} = await vite.ssrLoadModule('/src/i18n/en.tsx');
  assert.deepEqual(hojas(en), hojas(es));
  const {cambio: _c, ...resto} = en;
  const textos = (o: unknown): string[] => (typeof o === 'string' ? [o] : o && typeof o === 'object' ? Object.values(o).flatMap(textos) : []);
  for (const t of textos(resto)) assert.doesNotMatch(t, /[áéíóúñ¿¡«»]/i, t);
});

test('todos los textos de los datos tienen traducción', async () => {
  const {TEXTOS_EN, HIPOTESIS_EN, CAMBIOS_EN} = await vite.ssrLoadModule('/src/i18n/datos.ts');
  const hay = (t: string) => assert.ok(TEXTOS_EN[t], `falta la traducción de «${t}» en src/i18n/datos.ts`);
  const lab = json('laboratorio.json'), esc = json('escalones.json');
  for (const f of ['dias.json', 'escalones.json', 'examen.json', 'laboratorio.json', 'sensibilidades.json', 'vivo-ensayo/vivo.json']) hay(json(f).aviso);
  for (const f of readdirSync(new URL('dias/', datos))) { const d = json(`dias/${f}`); hay(d.titulo); hay(d.nota); }
  for (const d of json('dias.json').dias) hay(d.titulo);
  for (const r of json('vivo-ensayo/resultados.json')) hay(r.aplicado);
  hay(esc.nombre);
  for (const e of lab.experimentos) {
    assert.ok(HIPOTESIS_EN[e.id], `falta la hipótesis de ${e.id}`);
    assert.equal(HIPOTESIS_EN[e.id].split(':')[0], e.hipotesis.split(':')[0]);
    if (e.resultado) hay(e.resultado.nombre);
  }
  for (const e of lab.eventos) {
    if (!e.datos?.motivo) continue;
    assert.ok(CAMBIOS_EN[e.n]?.motivo, `falta el cambio de regla #${e.n}`);
    if (e.datos.aplica_a) assert.ok(CAMBIOS_EN[e.n].aplica_a);
  }
});

test('rutas: /en es inglés y /en-vivo sigue siendo español', async () => {
  const {parte, direccion} = await vite.ssrLoadModule('/src/i18n/idioma.ts');
  assert.deepEqual(parte('/'), {idioma: 'es', ruta: '/'});
  assert.deepEqual(parte('/en-vivo'), {idioma: 'es', ruta: '/en-vivo'});
  assert.deepEqual(parte('/en'), {idioma: 'en', ruta: '/'});
  assert.deepEqual(parte('/en/'), {idioma: 'en', ruta: '/'});
  assert.deepEqual(parte('/en/en-vivo/'), {idioma: 'en', ruta: '/en-vivo'});
  for (const r of ['/', '/en-vivo', '/laboratorio']) for (const i of ['es', 'en']) assert.deepEqual(parte(direccion(r, i)), {idioma: i, ruta: r});
});

test('formatos en-GB y es-ES', async () => {
  const f = await vite.ssrLoadModule('/src/lib/formato.ts');
  assert.deepEqual([f.eur(8.453), f.eurSigno(-3.67), f.eurSigno(6.55), f.pct(0.34, 0), f.eurPor(0.1435, 'kWh', 3), f.eur(null), f.fecha('2027-01-04')],
    ['€8.45', '−€3.67', '+€6.55', '34%', '€0.144/kWh', '—', '4 January 2027']);
  location.pathname = '/en-vivo';
  assert.deepEqual([f.eur(8.453), f.eurSigno(-3.67), f.eurSigno(6.55), f.pct(0.34, 0), f.eurPor(0.15, 'kWh', 3), f.fecha('2027-01-04')],
    ['8,45 €', '−3,67 €', '+6,55 €', '34 %', '0,150 €/kWh', '4 de enero de 2027']);
});
