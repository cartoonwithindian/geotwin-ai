import * as THREE from 'three';

export const THEME = Object.freeze({
  day: {
    background: 0xdfe8ef,
    fog: 0xdfe8ef,
    ground: 0x9aa7aa,
    gridMajor: 0x64737b,
    gridMinor: 0x839197,
    exposure: 1.05,
  },
  night: {
    background: 0x070b10,
    fog: 0x070b10,
    ground: 0x1b262b,
    gridMajor: 0x2f4550,
    gridMinor: 0x22333c,
    exposure: 1.0,
  },
});

export function createRenderer(container, { onContextLost } = {}) {
  const renderer = new THREE.WebGLRenderer({
    antialias: true,
    alpha: false,
    powerPreference: 'high-performance',
    stencil: false,
  });
  renderer.setPixelRatio(Math.min(globalThis.devicePixelRatio || 1, 2));
  renderer.setSize(container.clientWidth || 1, container.clientHeight || 1, false);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.domElement.className = 'webgl-canvas';
  renderer.domElement.setAttribute('aria-label', 'Interactive 3D model viewport');
  renderer.domElement.addEventListener('webglcontextlost', (event) => {
    event.preventDefault();
    onContextLost?.();
  });
  container.append(renderer.domElement);
  return renderer;
}

export function createScene() {
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(THEME.day.background);
  scene.fog = new THREE.Fog(THEME.day.fog, 700, 6500);
  return scene;
}

export function createContentRoot(scene) {
  const root = new THREE.Group();
  root.name = 'GeoTwinContent';
  const layers = {
    model: new THREE.Group(),
    terrain: new THREE.Group(),
    paths: new THREE.Group(),
    labels: new THREE.Group(),
    grid: new THREE.Group(),
    selection: new THREE.Group(),
  };
  layers.model.name = 'ModelLayer';
  layers.terrain.name = 'TerrainLayer';
  layers.paths.name = 'PathsLayer';
  layers.labels.name = 'LabelsLayer';
  layers.grid.name = 'GridLayer';
  layers.selection.name = 'SelectionLayer';
  Object.values(layers).forEach((group) => root.add(group));
  scene.add(root);
  return { root, layers };
}

export function applyTheme(scene, renderer, mode, grid) {
  const theme = THEME[mode] ?? THEME.day;
  scene.background = new THREE.Color(theme.background);
  if (scene.fog) {
    scene.fog.color.setHex(theme.fog);
    scene.fog.near = 700;
    scene.fog.far = mode === 'night' ? 5000 : 6500;
  }
  renderer.toneMappingExposure = theme.exposure;
  if (grid) {
    grid.material.opacity = mode === 'night' ? 0.28 : 0.2;
    grid.material.color?.setHex(theme.gridMajor);
  }
  return theme;
}

const textureKeys = ['map', 'normalMap', 'roughnessMap', 'metalnessMap', 'emissiveMap', 'aoMap', 'alphaMap'];

export function disposeObject(root, { disposeMaterials = true } = {}) {
  if (!root) return;
  root.traverse?.((object) => {
    if (object.geometry?.dispose) object.geometry.dispose();
    if (!disposeMaterials) return;
    const materials = Array.isArray(object.material) ? object.material : [object.material];
    materials.filter(Boolean).forEach((material) => {
      for (const key of textureKeys) {
        if (material[key]?.dispose) material[key].dispose();
      }
      material.dispose?.();
    });
  });
}

export function removeChildren(group) {
  if (!group) return;
  while (group.children.length) {
    const child = group.children.pop();
    disposeObject(child);
  }
}
