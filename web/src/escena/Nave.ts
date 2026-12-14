import * as THREE from 'three';

import {mergeGeometries} from 'three/addons/utils/BufferGeometryUtils.js';

/**
 * Nave industrial low-poly (cliente hipotético): cubierta en diente de sierra con placas,
 * cámara de frío, batería en armario, cuadro general, tres furgonetas con cargador y la
 * acometida. La energía viaja por canalizaciones que siguen la geometría (cubierta, fachada,
 * suelo) con pulsos de luz en el sentido del flujo; el grosor crece con los kW y el color dice
 * de dónde viene. Los equipos muestran su estado: nivel de la batería, carga de cada
 * furgoneta, brillo de las placas y tono de la cámara según su temperatura.
 */

export type Flujos = {
  fv: number; imp: number; exp: number; carga: number; descarga: number;
  nave: number; frio: number; ve: [number, number, number];
};
export type EstadoNave = {
  hora: number; soc: number; flujos: Flujos; furgonetas: [boolean, boolean, boolean]; diaAnio: number;
  /** Progreso de la carga de cada furgoneta en su sesión (0 a 1). */
  cargaVe: [number, number, number];
  /** Temperatura de la cámara de frío (°C). */
  tFrio: number;
  /** Producción FV relativa a la potencia del inversor (0 a 1). */
  fvRel: number;
};
export type Ancla = {id: string; x: number; y: number};

const C = {
  suelo: 0xd9d2c3, patio: 0xe7e1d4, asfalto: 0x6d6c68, linea: 0xf1ece2,
  muro: 0xe9e3d6, muro2: 0xcfc6b4, zocalo: 0x8a8173, cubierta: 0xb9b1a2, cristal: 0x8fb3c2,
  placa: 0x23344a, marco: 0xc9ccd0, frio: 0xf4f6f6, frio2: 0xd3dde0, grafito: 0x2e3331,
  furgo: 0xf6f4ef, rueda: 0x24272a, poste: 0x7b6a55, arbol: 0x6f8f6a, arbol2: 0x5c7d5a,
  ambar: 0xe9a23b, coral: 0xd2553f, teal: 0x2f8f83, tinta: 0x1c211f,
};
const AMBAR = new THREE.Color(C.ambar), CORAL = new THREE.Color(C.coral), TEAL = new THREE.Color(C.teal);
const FRIO_OK = new THREE.Color(0xe3eef3), FRIO_TIBIO = new THREE.Color(0xf3dccb);

const R0 = 0.1; // radio con el que se construye el cable; el shader lo ensancha según los kW
type P3 = [number, number, number];
type Cable = {id: string; mesh: THREE.Mesh; u: {uCol: {value: THREE.Color}; uOn: {value: number}; uR: {value: number}; uT: {value: number}; uDir: {value: number}}; escala: number};

/** Tramos rectos (cilindros) con rótulas (esferas); aS = distancia recorrida desde el origen. */
function geoCable(pts: P3[]) {
  const partes: THREE.BufferGeometry[] = [];
  let s0 = 0;
  const a = new THREE.Vector3(), b = new THREE.Vector3(), d = new THREE.Vector3(), y = new THREE.Vector3(0, 1, 0);
  const conS = (g: THREE.BufferGeometry, f: (v: THREE.Vector3) => number) => {
    const p = g.attributes.position, arr = new Float32Array(p.count), v = new THREE.Vector3();
    for (let i = 0; i < p.count; i++) arr[i] = f(v.fromBufferAttribute(p, i));
    g.setAttribute('aS', new THREE.BufferAttribute(arr, 1));
    g.deleteAttribute('uv');
    return g;
  };
  for (let i = 0; i < pts.length - 1; i++) {
    a.set(...pts[i]); b.set(...pts[i + 1]);
    const L = d.subVectors(b, a).length();
    const ini = s0;
    const g = new THREE.CylinderGeometry(R0, R0, L, 8, Math.max(1, Math.round(L * 2)), true);
    g.translate(0, L / 2, 0);
    conS(g, (v) => ini + v.y);
    g.applyQuaternion(new THREE.Quaternion().setFromUnitVectors(y, d.clone().normalize()));
    g.translate(a.x, a.y, a.z);
    partes.push(g);
    s0 += L;
    if (i < pts.length - 2) {
      const e = new THREE.SphereGeometry(R0, 8, 6);
      conS(e, () => s0);
      e.translate(b.x, b.y, b.z);
      partes.push(e);
    }
  }
  return mergeGeometries(partes, false)!;
}

const VERT = /* glsl */ `
attribute float aS;
uniform float uR;
varying float vS; varying vec3 vN;
void main() {
  vS = aS; vN = normal;
  vec3 p = position + normal * (uR - ${R0.toFixed(2)});
  gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
}`;
const FRAG = /* glsl */ `
uniform vec3 uCol; uniform float uOn; uniform float uT; uniform float uDir;
varying float vS; varying vec3 vN;
void main() {
  float luz = 0.62 + 0.38 * max(dot(normalize(vN), normalize(vec3(0.35, 1.0, 0.55))), 0.0);
  vec3 apagado = vec3(0.70, 0.68, 0.64);
  vec3 base = mix(apagado, uCol * 0.82, uOn) * luz;
  // Pulsos cortos cada 2,6 m que avanzan en el sentido del flujo
  float x = fract((vS - uDir * uT) / 2.6);
  float pulso = exp(-pow((x - 0.5) * 2.6 / 0.34, 2.0)) * uOn;
  gl_FragColor = vec4(mix(base, min(uCol * 1.35 + 0.25, vec3(1.0)), pulso), 1.0);
}`;

export class Nave {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 400);
  private sol = new THREE.DirectionalLight(0xfff1dc, 2.2);
  private hemi = new THREE.HemisphereLight(0xf3efe6, 0x8c8272, 1.1);
  private cables: Cable[] = [];
  private tanque!: THREE.Mesh; private tanqueMat!: THREE.MeshStandardMaterial;
  private placasMat!: THREE.MeshStandardMaterial; private frioMat!: THREE.MeshStandardMaterial;
  private barrasVe: {g: THREE.Group; fill: THREE.Mesh; mat: THREE.MeshBasicMaterial}[] = [];
  private ventanas!: THREE.MeshStandardMaterial;
  private aspas: THREE.Object3D[] = [];
  private furgos: THREE.Group[] = [];
  private luzCargador: THREE.MeshBasicMaterial[] = [];
  private estado: EstadoNave | null = null;
  private anclas3d: {id: string; v: THREE.Vector3}[] = [];
  private raf = 0; private t0 = 0; private tiempo = 0;
  private visible = true; private enPantalla = true;
  private obs: IntersectionObserver; private ro: ResizeObserver;
  private cielo = {dia: new THREE.Color(0xdfe3dc), alba: new THREE.Color(0xe8cdb0), noche: new THREE.Color(0x232a33)};
  private fondo = new THREE.Color();
  private w = 1; private h = 1;

  constructor(private caja: HTMLElement, private op: {movil: boolean; reducido: boolean; onAnclas: (a: Ancla[]) => void}) {
    this.renderer = new THREE.WebGLRenderer({antialias: true, powerPreference: 'high-performance', alpha: false});
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, op.movil ? 1.5 : 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.domElement.setAttribute('aria-hidden', 'true');
    caja.appendChild(this.renderer.domElement);

    this.cam.position.set(46, 40, 52);
    this.cam.lookAt(0, 1.5, 3);
    this.sol.castShadow = true;
    const s = op.movil ? 1024 : 2048;
    this.sol.shadow.mapSize.set(s, s);
    Object.assign(this.sol.shadow.camera, {left: -34, right: 34, top: 34, bottom: -34, near: 1, far: 140});
    this.sol.shadow.bias = -0.0008;
    this.sol.shadow.normalBias = 0.04;
    this.scene.add(this.sol, this.sol.target, this.hemi);

    this.construir();

    this.ro = new ResizeObserver(() => this.medir());
    this.ro.observe(caja);
    this.obs = new IntersectionObserver(([e]) => { this.enPantalla = e.isIntersecting; this.bucle(); }, {threshold: 0});
    this.obs.observe(caja);
    document.addEventListener('visibilitychange', this.vis);
    this.medir();
  }

  private vis = () => { this.visible = document.visibilityState === 'visible'; this.bucle(); };

  // --- construcción ----------------------------------------------------------------------
  private mat(color: number, o: Partial<THREE.MeshStandardMaterialParameters> = {}) {
    return new THREE.MeshStandardMaterial({color, roughness: 0.86, metalness: 0, flatShading: true, ...o});
  }
  private caja3(w: number, h: number, d: number, m: THREE.Material, x: number, y: number, z: number, sombra = true) {
    const me = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m);
    me.position.set(x, y, z);
    me.castShadow = sombra; me.receiveShadow = true;
    this.scene.add(me);
    return me;
  }

  private construir() {
    // Suelo, patio y vial
    const suelo = new THREE.Mesh(new THREE.PlaneGeometry(220, 220), this.mat(C.suelo));
    suelo.rotation.x = -Math.PI / 2; suelo.receiveShadow = true; this.scene.add(suelo);
    const patio = new THREE.Mesh(new THREE.PlaneGeometry(62, 40), this.mat(C.patio));
    patio.rotation.x = -Math.PI / 2; patio.position.set(-1, 0.02, 4); patio.receiveShadow = true; this.scene.add(patio);
    const vial = new THREE.Mesh(new THREE.PlaneGeometry(220, 7), this.mat(C.asfalto));
    vial.rotation.x = -Math.PI / 2; vial.position.set(0, 0.03, 27.5); vial.receiveShadow = true; this.scene.add(vial);
    for (let x = -100; x < 100; x += 6) {
      const r = new THREE.Mesh(new THREE.PlaneGeometry(2.6, 0.22), this.mat(C.linea));
      r.rotation.x = -Math.PI / 2; r.position.set(x, 0.04, 27.5); this.scene.add(r);
    }
    // Plazas de las furgonetas
    for (let i = 0; i < 4; i++) {
      const r = new THREE.Mesh(new THREE.PlaneGeometry(0.18, 7), this.mat(C.linea));
      r.rotation.x = -Math.PI / 2; r.position.set(-12.2 + i * 5, 0.04, 16); this.scene.add(r);
    }

    // Nave: 24 x 16 x 7, fachada sur hacia +z
    const W = 24, D = 16, H = 7;
    const muro = this.mat(C.muro);
    this.caja3(W, H, D, muro, 0, H / 2, 0);
    this.caja3(W + 0.1, 1.1, D + 0.1, this.mat(C.zocalo), 0, 0.55, 0, false);
    // Banda de ventanas (emisivas de noche) y puerta seccional
    this.ventanas = this.mat(0x3b4650, {emissive: new THREE.Color(0xffc879), emissiveIntensity: 0});
    for (let i = 0; i < 7; i++) this.caja3(2.2, 0.9, 0.12, this.ventanas, -10 + i * 2.9, 5.2, D / 2 + 0.02, false);
    this.caja3(4.2, 4.4, 0.16, this.mat(C.muro2), -2, 2.2, D / 2 + 0.04, false);
    for (let i = 0; i < 6; i++) this.caja3(4.2, 0.05, 0.2, this.mat(0xb3a993), -2, 0.6 + i * 0.7, D / 2 + 0.12, false);
    this.caja3(1.1, 2.3, 0.14, this.mat(0x6b737a), 4.4, 1.15, D / 2 + 0.04, false);

    // Cubierta en diente de sierra: 4 dientes a lo largo de z; faldón con placas al sur
    const dientes = 4, prof = D / dientes, alto = 1.7;
    const placasPorFila = 22;
    const geoPlaca = new THREE.BoxGeometry(0.98, 0.06, prof * 0.86);
    this.placasMat = this.mat(C.placa, {roughness: 0.38, metalness: 0.35, flatShading: false, emissive: new THREE.Color(0x6f9fd8), emissiveIntensity: 0});
    const placas = new THREE.InstancedMesh(geoPlaca, this.placasMat, dientes * placasPorFila);
    placas.castShadow = true; placas.receiveShadow = true;
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), e = new THREE.Euler();
    const ang = Math.atan2(alto, prof);
    const cub = this.mat(C.cubierta), cristal = this.mat(C.cristal, {roughness: 0.2, metalness: 0.1});
    let k = 0;
    for (let i = 0; i < dientes; i++) {
      const z0 = D / 2 - i * prof; // borde sur del diente
      const forma = new THREE.Shape();
      forma.moveTo(0, 0); forma.lineTo(prof, 0); forma.lineTo(prof, alto); forma.closePath();
      const geo = new THREE.ExtrudeGeometry(forma, {depth: W, bevelEnabled: false});
      const me = new THREE.Mesh(geo, cub);
      me.rotation.y = Math.PI / 2;
      me.position.set(-W / 2, H, z0);
      me.castShadow = true; me.receiveShadow = true;
      this.scene.add(me);
      // Lucernario vertical al norte
      this.caja3(W - 0.4, alto * 0.7, 0.08, cristal, 0, H + alto * 0.45, z0 - prof + 0.05, false);
      for (let j = 0; j < placasPorFila; j++) {
        e.set(ang, 0, 0);
        q.setFromEuler(e);
        m4.compose(new THREE.Vector3(-W / 2 + 1.1 + j * 1.04, H + alto / 2 + 0.1, z0 - prof / 2), q, new THREE.Vector3(1, 1, 1));
        placas.setMatrixAt(k++, m4);
      }
    }
    this.scene.add(placas);

    // Cámara de frío adosada al este con condensadores
    const frio = this.frioMat = this.mat(C.frio);
    this.caja3(7, 5.6, 10, frio, W / 2 + 3.5, 2.8, -3);
    for (let i = 0; i < 5; i++) this.caja3(0.05, 5.4, 10.05, this.mat(C.frio2), W / 2 + 0.9 + i * 1.3, 2.8, -3, false);
    this.caja3(2, 3, 0.15, this.mat(0xc8d3d6), W / 2 + 3.5, 1.5, 2.04, false);
    for (let i = 0; i < 2; i++) {
      const x = W / 2 + 2.2 + i * 2.8;
      this.caja3(2.2, 1, 2.2, this.mat(0xa9b0b2), x, 6.1, -5);
      const aspa = new THREE.Group();
      for (let a = 0; a < 3; a++) {
        const pala = new THREE.Mesh(new THREE.BoxGeometry(1.6, 0.04, 0.32), this.mat(0x3a4044));
        pala.rotation.y = (a * Math.PI) / 3; aspa.add(pala);
      }
      aspa.position.set(x, 6.65, -5);
      this.scene.add(aspa); this.aspas.push(aspa);
    }

    // Batería (armario) + convertidor, con barra de carga en la cara sur
    const graf = this.mat(C.grafito, {roughness: 0.6});
    this.caja3(2.6, 2.5, 1.6, graf, 16.5, 1.25, 7);
    this.caja3(1.3, 2.1, 1.2, graf, 19, 1.05, 7);
    this.caja3(5.4, 0.2, 2.6, this.mat(0xb8b0a0), 17.4, 0.1, 7, false);
    // Ventana del depósito: el nivel sube y baja con el SoC
    this.caja3(2.1, 1.95, 0.06, new THREE.MeshStandardMaterial({color: 0x121716, roughness: 0.3}), 16.5, 1.3, 7.82, false);
    this.tanqueMat = new THREE.MeshStandardMaterial({color: C.teal, emissive: new THREE.Color(C.teal), emissiveIntensity: 0.35, roughness: 0.4});
    this.tanque = new THREE.Mesh(new THREE.BoxGeometry(1.95, 1.8, 0.08), this.tanqueMat);
    this.tanque.geometry.translate(0, 0.9, 0);
    this.tanque.position.set(16.5, 0.4, 7.86);
    this.scene.add(this.tanque);
    for (const f of [0.1, 0.9]) this.caja3(2.1, 0.03, 0.1, new THREE.MeshBasicMaterial({color: 0x8a948f}), 16.5, 0.4 + 1.8 * f, 7.9, false);

    // Cuadro general (nodo de reparto) en la fachada sur
    this.caja3(1.6, 2.0, 0.5, this.mat(0x9aa3a8), 8.4, 1.0, D / 2 + 0.25);

    // Acometida: centro de transformación y apoyo de línea
    this.caja3(3.4, 2.6, 2.4, this.mat(0xc4bba9), -18, 1.3, 7);
    this.caja3(3.6, 0.25, 2.6, this.mat(0x8f8676), -18, 2.72, 7, false);
    const poste = this.mat(C.poste);
    this.caja3(0.35, 11, 0.35, poste, -25, 5.5, 7);
    this.caja3(0.25, 0.25, 4.2, poste, -25, 10.4, 7);
    const hilo = new THREE.LineBasicMaterial({color: 0x3a3a36});
    for (const dz of [-1.8, 0, 1.8]) {
      const g = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(-25, 10.5, 7 + dz), new THREE.Vector3(-45, 9.6, 7 + dz), new THREE.Vector3(-70, 10.5, 7 + dz)]);
      this.scene.add(new THREE.Line(g, hilo));
    }
    const baj = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(-25, 10.3, 7), new THREE.Vector3(-21, 5, 7), new THREE.Vector3(-18, 2.7, 7)]);
    this.scene.add(new THREE.Line(baj, hilo));

    // Furgonetas y cargadores (plazas en el patio sur)
    for (let i = 0; i < 3; i++) {
      const x = -9.7 + i * 5;
      this.caja3(0.5, 1.6, 0.4, this.mat(0x5d6568), x + 1.6, 0.8, 11.6);
      const luz = new THREE.MeshBasicMaterial({color: 0x48524f});
      this.luzCargador.push(luz);
      const l = new THREE.Mesh(new THREE.BoxGeometry(0.3, 0.3, 0.05), luz);
      l.position.set(x + 1.6, 1.25, 11.83); this.scene.add(l);
      this.furgos.push(this.furgoneta(x, 15.6));
      // Barra de carga sobre el techo de la furgoneta
      const g = new THREE.Group();
      const marco = new THREE.Mesh(new THREE.BoxGeometry(2.0, 0.34, 0.5), new THREE.MeshBasicMaterial({color: 0x2a302e}));
      const mat = new THREE.MeshBasicMaterial({color: 0x56d39a});
      const fill = new THREE.Mesh(new THREE.BoxGeometry(1.84, 0.22, 0.54), mat);
      fill.geometry.translate(0.92, 0, 0);
      fill.position.x = -0.92;
      g.add(marco, fill);
      g.position.set(x, 3.25, 15.6);
      this.scene.add(g);
      this.barrasVe.push({g, fill, mat});
    }

    // Árboles low-poly
    const hoja = this.mat(C.arbol), hoja2 = this.mat(C.arbol2), tronco = this.mat(0x7a6650);
    const arboles: [number, number, number][] = [[-30, -10, 1.2], [-34, 2, 1], [-28, 16, 0.9], [30, -14, 1.1], [34, 4, 0.95], [28, 18, 0.8], [-6, -20, 1.1], [10, -22, 1], [-20, -18, 0.9]];
    arboles.forEach(([x, z, s], i) => {
      this.caja3(0.4 * s, 2 * s, 0.4 * s, tronco, x, s, z);
      const copa = new THREE.Mesh(new THREE.IcosahedronGeometry(2.1 * s, 0), i % 2 ? hoja : hoja2);
      copa.position.set(x, 3.2 * s, z); copa.castShadow = true; this.scene.add(copa);
    });

    // Puntos de referencia para las etiquetas HTML
    this.anclas3d = [
      {id: 'fv', v: new THREE.Vector3(-4, H + alto + 0.6, -2)},
      {id: 'bateria', v: new THREE.Vector3(17.2, 2.9, 7)},
      {id: 'frio', v: new THREE.Vector3(W / 2 + 3.5, 6.8, -3)},
      {id: 've', v: new THREE.Vector3(-5, 2.6, 16)},
      {id: 'red', v: new THREE.Vector3(-22, 11.4, 7)},
      {id: 'nave', v: new THREE.Vector3(-6, 4.2, D / 2)},
    ];

    // Canalizaciones: siguen cubierta, fachada y suelo hasta el cuadro general (x 7,6 a 9,2)
    const zf = D / 2 + 0.16, ys = 0.14;
    const lista: [string, P3[], number][] = [
      ['fv', [[-8, H + 0.95, 6.3], [-8, H + 0.35, zf], [7.75, H + 0.35, zf], [7.75, 2.0, zf]], 80],
      ['red', [[-16.3, 1.0, 8.2], [-16.3, ys, 9.5], [7.75, ys, 9.5], [7.75, ys, 8.62], [7.75, 0.3, 8.6]], 80],
      ['bat', [[15.6, 0.9, 7.86], [15.6, ys, 10.3], [9.0, ys, 10.3], [9.0, ys, 8.62], [9.0, 0.3, 8.6]], 108],
      ['nave', [[8.0, 2.0, zf], [8.0, 2.75, zf], [5.4, 2.75, zf], [5.4, 2.75, D / 2 - 0.05]], 30],
      ['frio', [[8.8, 2.0, zf], [8.8, 3.1, zf], [12.15, 3.1, zf], [12.15, 3.1, 2.2], [13.0, 3.1, 2.2]], 40],
      ['ve0', [[8.05, 0.3, 8.6], [8.05, ys, 8.62], [8.05, ys, 10.75], [-8.1, ys, 10.75], [-8.1, ys, 11.45], [-8.1, 0.5, 11.42]], 11],
      ['ve1', [[8.3, 0.3, 8.6], [8.3, ys, 8.62], [8.3, ys, 11.05], [-3.1, ys, 11.05], [-3.1, ys, 11.45], [-3.1, 0.5, 11.42]], 11],
      ['ve2', [[8.55, 0.3, 8.6], [8.55, ys, 8.62], [8.55, ys, 11.35], [1.9, ys, 11.35], [1.9, ys, 11.45], [1.9, 0.5, 11.42]], 11],
    ];
    for (const [id, pts, escala] of lista) {
      const u = {uCol: {value: new THREE.Color()}, uOn: {value: 0}, uR: {value: 0.07}, uT: {value: 0}, uDir: {value: 1}};
      const mesh = new THREE.Mesh(geoCable(pts), new THREE.ShaderMaterial({vertexShader: VERT, fragmentShader: FRAG, uniforms: u}));
      mesh.renderOrder = 2;
      this.scene.add(mesh);
      this.cables.push({id, mesh, u, escala});
    }
  }

  private furgoneta(x: number, z: number) {
    const g = new THREE.Group();
    const cuerpo = this.mat(C.furgo, {roughness: 0.55});
    const add = (geo: THREE.BufferGeometry, m: THREE.Material, px: number, py: number, pz: number) => {
      const me = new THREE.Mesh(geo, m); me.position.set(px, py, pz); me.castShadow = true; me.receiveShadow = true; g.add(me); return me;
    };
    add(new THREE.BoxGeometry(2.3, 2.3, 4.2), cuerpo, 0, 1.55, 0.5);
    const cab = new THREE.CylinderGeometry(1, 1.3, 1.2, 4, 1);
    cab.rotateY(Math.PI / 4); cab.rotateX(Math.PI / 2); cab.scale(1.15, 0.85, 1);
    add(cab, cuerpo, 0, 1.15, -2.0);
    add(new THREE.BoxGeometry(2.0, 0.75, 0.06), this.mat(0x2d3a44, {roughness: 0.25}), 0, 2.0, -1.62);
    add(new THREE.BoxGeometry(2.32, 0.28, 4.22), this.mat(C.teal), 0, 1.0, 0.5);
    const rueda = new THREE.CylinderGeometry(0.42, 0.42, 0.3, 10);
    rueda.rotateZ(Math.PI / 2);
    for (const [rx, rz] of [[-1.05, -1.7], [1.05, -1.7], [-1.05, 1.7], [1.05, 1.7]]) add(rueda, this.mat(C.rueda), rx, 0.42, rz);
    g.position.set(x, 0, z);
    this.scene.add(g);
    return g;
  }

  // --- estado y animación ------------------------------------------------------------------
  set(e: EstadoNave) {
    this.estado = e;
    this.luz(e);
    this.tanque.scale.y = Math.max(0.03, Math.min(1, e.soc));
    const activa = e.flujos.carga > 0.5 || e.flujos.descarga > 0.5;
    this.tanqueMat.emissiveIntensity = activa ? 0.65 : 0.3;
    this.placasMat.emissiveIntensity = 0.42 * Math.min(1, Math.max(0, e.fvRel));
    // 0,5 °C (consigna baja) frío azulado; 3,5 °C (tope) tono cálido
    this.frioMat.color.copy(FRIO_OK).lerp(FRIO_TIBIO, Math.min(1, Math.max(0, (e.tFrio - 1.0) / 2.5)));
    e.furgonetas.forEach((v, i) => {
      this.furgos[i].visible = v;
      const b = this.barrasVe[i];
      b.g.visible = v;
      b.fill.scale.x = Math.max(0.04, Math.min(1, e.cargaVe[i]));
      b.mat.color.set(e.flujos.ve[i] > 0.2 ? 0x56d39a : 0x9fb8ad);
    });
    e.flujos.ve.forEach((kw, i) => this.luzCargador[i].color.set(kw > 0.2 ? 0x56d39a : e.furgonetas[i] ? 0xd9b64a : 0x48524f));
    if (this.op.reducido || !this.raf) this.pintar(0);
  }

  private luz(e: EstadoNave) {
    // Sol aproximado para Zaragoza: elevación máxima según la estación, de este a oeste.
    const decl = 23.44 * Math.sin(((2 * Math.PI) / 365) * (e.diaAnio - 81));
    const maxElev = (90 - 41.65 + decl) * (Math.PI / 180);
    const semiDia = (Math.acos(-Math.tan(41.65 * Math.PI / 180) * Math.tan(decl * Math.PI / 180)) * 12) / Math.PI;
    const mediodia = 13.9 - (e.diaAnio > 87 && e.diaAnio < 300 ? 0 : 1); // hora solar en hora oficial
    const x = (e.hora - mediodia) / semiDia; // -1 amanecer, 1 ocaso
    const elev = Math.max(-0.25, Math.cos((x * Math.PI) / 2)) * maxElev * (Math.abs(x) <= 1 ? 1 : -0.3);
    const az = Math.max(-1.2, Math.min(1.2, x)) * (Math.PI / 2) * 0.95;
    const d = 60;
    const elevC = Math.max(elev, 0.08);
    this.sol.position.set(-Math.sin(az) * Math.cos(elevC) * d, Math.sin(elevC) * d, Math.cos(az) * Math.cos(elevC) * d + 6);
    const luzDia = THREE.MathUtils.smoothstep(elev, -0.05, 0.25);
    const dorada = 1 - THREE.MathUtils.smoothstep(elev, 0.05, 0.45);
    this.sol.intensity = 2.4 * luzDia;
    this.sol.color.setRGB(1, 0.93 - 0.18 * dorada, 0.84 - 0.3 * dorada);
    this.hemi.intensity = 0.35 + 0.85 * luzDia;
    this.hemi.color.setRGB(0.78 + 0.18 * luzDia, 0.82 + 0.13 * luzDia, 0.92 + 0.0 * luzDia);
    this.fondo.copy(this.cielo.noche).lerp(this.cielo.alba, THREE.MathUtils.smoothstep(elev, -0.12, 0.05)).lerp(this.cielo.dia, THREE.MathUtils.smoothstep(elev, 0.05, 0.4));
    this.renderer.setClearColor(this.fondo);
    this.ventanas.emissiveIntensity = (1 - luzDia) * 1.4;
  }

  private colorCargas(f: Flujos, out: THREE.Color) {
    const s = f.fv + f.imp + f.descarga;
    if (s < 0.01) return out.copy(TEAL);
    out.setRGB(0, 0, 0);
    out.r = (AMBAR.r * f.fv + CORAL.r * f.imp + TEAL.r * f.descarga) / s;
    out.g = (AMBAR.g * f.fv + CORAL.g * f.imp + TEAL.g * f.descarga) / s;
    out.b = (AMBAR.b * f.fv + CORAL.b * f.imp + TEAL.b * f.descarga) / s;
    return out;
  }

  private pintar(dt: number) {
    const e = this.estado;
    if (!e) return;
    const f = e.flujos;
    if (!this.op.reducido) this.tiempo += dt;
    const mezcla = this.colorCargas(f, new THREE.Color());
    for (const c of this.cables) {
      let kw = 0, dir = 1, color = mezcla;
      switch (c.id) {
        case 'fv': kw = f.fv; color = AMBAR; break;
        case 'red': kw = Math.max(f.imp, f.exp); dir = f.exp > f.imp ? -1 : 1; color = f.exp > f.imp ? AMBAR : CORAL; break;
        case 'bat': kw = Math.max(f.carga, f.descarga); dir = f.carga > f.descarga ? -1 : 1; color = f.carga > f.descarga ? this.colorCarga(f) : TEAL; break;
        case 'nave': kw = f.nave; break;
        case 'frio': kw = f.frio; break;
        default: kw = f.ve[Number(c.id[2])];
      }
      const on = kw > 0.2 ? 1 : 0;
      c.u.uOn.value = on;
      c.u.uCol.value.copy(color);
      c.u.uR.value = on ? 0.1 + 0.26 * Math.sqrt(Math.min(1, kw / c.escala)) : 0.07;
      c.u.uDir.value = dir;
      c.u.uT.value = this.tiempo * 3.2;
    }
    const giro = (f.frio / 40) * 9;
    if (!this.op.reducido) this.aspas.forEach((a, i) => { a.rotation.y += dt * giro * (1 + i * 0.07); });
    this.renderer.render(this.scene, this.cam);
  }

  /** Color de lo que entra en la batería: FV y red en proporción. */
  private colorCarga(f: Flujos) {
    const fv = Math.max(0, Math.min(f.carga, f.fv - f.nave - f.frio)), red = Math.max(0, f.carga - fv);
    const s = fv + red;
    return s < 0.01 ? AMBAR : new THREE.Color().copy(CORAL).lerp(AMBAR, fv / s);
  }

  private bucle() {
    const activo = this.visible && this.enPantalla && !this.op.reducido;
    if (activo && !this.raf) {
      this.t0 = performance.now();
      const paso = (ahora: number) => {
        const dt = Math.min(0.05, (ahora - this.t0) / 1000);
        this.t0 = ahora;
        this.pintar(dt);
        this.raf = requestAnimationFrame(paso);
      };
      this.raf = requestAnimationFrame(paso);
    } else if (!activo && this.raf) {
      cancelAnimationFrame(this.raf); this.raf = 0;
    }
  }

  private medir() {
    const r = this.caja.getBoundingClientRect();
    this.w = Math.max(1, r.width); this.h = Math.max(1, r.height);
    this.renderer.setSize(this.w, this.h, false);
    const asp = this.w / this.h;
    // Encaje: ancho mínimo visible de la escena según el formato del lienzo
    const ancho = asp < 1.05 ? 40 : asp < 1.4 ? 60 : 68;
    const alto = Math.max(ancho / asp, asp < 1.05 ? 28 : 40);
    const anchoF = alto * asp;
    Object.assign(this.cam, {left: -anchoF / 2, right: anchoF / 2, top: alto / 2, bottom: -alto / 2});
    const T = asp < 1.05 ? new THREE.Vector3(2, 0, 5) : new THREE.Vector3(0, 0, 3.5);
    this.cam.position.copy(T).add(new THREE.Vector3(46, 40, 52));
    this.cam.lookAt(T);
    this.cam.updateProjectionMatrix();
    this.cam.updateMatrixWorld();
    const v = new THREE.Vector3();
    this.op.onAnclas(this.anclas3d.map((a) => {
      v.copy(a.v).project(this.cam);
      return {id: a.id, x: ((v.x + 1) / 2) * this.w, y: ((1 - v.y) / 2) * this.h};
    }));
    this.pintar(0);
    this.bucle();
  }

  destruir() {
    cancelAnimationFrame(this.raf); this.raf = 0;
    this.ro.disconnect(); this.obs.disconnect();
    document.removeEventListener('visibilitychange', this.vis);
    this.scene.traverse((o) => {
      const m = o as THREE.Mesh;
      m.geometry?.dispose();
      const mat = m.material as THREE.Material | THREE.Material[] | undefined;
      if (Array.isArray(mat)) mat.forEach((x) => x.dispose()); else mat?.dispose();
    });
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
