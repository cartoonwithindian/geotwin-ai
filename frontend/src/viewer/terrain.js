import * as THREE from 'three';
import { extractGeoJsonPolygons, geometryBounds, isFiniteNumber } from '../lib/geo.js';
import { THEME } from './scene.js';

const PATH_COLORS = {
  footway: 0x8d9a9e,
  service: 0x777f81,
  road: 0x5f6b70,
  plaza: 0x9aa4a3,
  unknown: 0x8c9699,
};

export function createGround(bounds, { mode = 'night', padding = 80 } = {}) {
  const width = Math.max(80, (bounds?.width ?? 200) + padding * 2);
  const depth = Math.max(80, (bounds?.depth ?? 200) + padding * 2);
  const centerX = Number.isFinite(bounds?.minX) ? (bounds.minX + bounds.maxX) / 2 : 0;
  const centerZ = Number.isFinite(bounds?.minZ) ? (bounds.minZ + bounds.maxZ) / 2 : 0;
  const theme = THEME[mode] ?? THEME.night;
  const geometry = new THREE.PlaneGeometry(width, depth, 1, 1);
  geometry.rotateX(-Math.PI / 2);
  const material = new THREE.MeshStandardMaterial({
    color: theme.ground,
    roughness: 0.96,
    metalness: 0,
    transparent: true,
    opacity: 0.92,
  });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.name = 'GroundPlane';
  mesh.position.set(centerX, -0.08, centerZ);
  mesh.receiveShadow = true;
  mesh.userData.layer = 'terrain';
  return mesh;
}

export function createGrid(bounds, { mode = 'night' } = {}) {
  const width = Math.max(160, (bounds?.width ?? 200) + 160);
  const depth = Math.max(160, (bounds?.depth ?? 200) + 160);
  const size = Math.ceil(Math.max(width, depth) / 100) * 100;
  const divisions = Math.max(10, Math.round(size / 25));
  const theme = THEME[mode] ?? THEME.night;
  const grid = new THREE.GridHelper(size, divisions, theme.gridMajor, theme.gridMinor);
  grid.name = 'SurveyGrid';
  if (bounds) {
    const centerX = Number.isFinite(bounds.minX) ? (bounds.minX + bounds.maxX) / 2 : 0;
    const centerZ = Number.isFinite(bounds.minZ) ? (bounds.minZ + bounds.maxZ) / 2 : 0;
    grid.position.set(centerX, 0.02, centerZ);
  }
  grid.material.transparent = true;
  grid.material.opacity = mode === 'night' ? 0.28 : 0.2;
  grid.material.depthWrite = false;
  grid.userData.layer = 'grid';
  return grid;
}

export function createAxes(size = 24) {
  const axes = new THREE.AxesHelper(size);
  axes.name = 'OriginAxes';
  axes.position.y = 0.06;
  axes.userData.layer = 'grid';
  return axes;
}

function interpolateElevation(x, z, samples) {
  if (!samples?.length) return 0;
  let totalWeight = 0;
  let elevation = 0;
  for (const sample of samples) {
    const dx = x - sample.x;
    const dz = z - sample.z;
    const distanceSq = dx * dx + dz * dz;
    if (distanceSq < 0.001) return sample.elevation;
    const weight = 1 / (distanceSq + 1);
    totalWeight += weight;
    elevation += sample.elevation * weight;
  }
  return totalWeight ? elevation / totalWeight : 0;
}

export function buildTerrainMesh(bounds, terrain, projection, { mode = 'night', segments = 36 } = {}) {
  if (!bounds) return null;
  const width = Math.max(20, bounds.width + 100);
  const depth = Math.max(20, bounds.depth + 100);
  const centerX = (bounds.minX + bounds.maxX) / 2;
  const centerZ = (bounds.minZ + bounds.maxZ) / 2;
  const samples = (terrain?.samples ?? [])
    .filter((sample) => isFiniteNumber(sample.lon) && isFiniteNumber(sample.lat))
    .map((sample) => {
      const point = projection.project(sample.lon, sample.lat, sample.elevation_m ?? 0);
      return { x: point.x, z: point.z, elevation: sample.elevation_m ?? 0 };
    });
  if (!samples.length && !isFiniteNumber(terrain?.elevation_m)) return null;

  const geometry = new THREE.PlaneGeometry(width, depth, segments, segments);
  geometry.rotateX(-Math.PI / 2);
  const positions = geometry.attributes.position;
  for (let i = 0; i < positions.count; i += 1) {
    const x = positions.getX(i) + centerX;
    const z = positions.getZ(i) + centerZ;
    const elevation = samples.length
      ? interpolateElevation(x, z, samples)
      : Number(terrain?.elevation_m ?? 0);
    positions.setY(i, elevation + 0.01);
  }
  positions.needsUpdate = true;
  geometry.computeVertexNormals();
  const material = new THREE.MeshStandardMaterial({
    color: mode === 'night' ? 0x334044 : 0x7f8d8c,
    roughness: 0.92,
    metalness: 0,
    side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.name = 'TerrainSurface';
  mesh.position.set(centerX, 0, centerZ);
  mesh.receiveShadow = true;
  mesh.userData.layer = 'terrain';
  return mesh;
}

function pathRibbon(points, width, elevation = 0) {
  if (points.length < 2) return null;
  const half = Math.max(0.35, width / 2);
  const vertices = [];
  const indices = [];
  let count = 0;
  for (let i = 0; i < points.length; i += 1) {
    const current = points[i];
    const previous = points[Math.max(0, i - 1)];
    const next = points[Math.min(points.length - 1, i + 1)];
    const dx = next.x - previous.x;
    const dz = next.z - previous.z;
    const length = Math.hypot(dx, dz) || 1;
    const nx = (-dz / length) * half;
    const nz = (dx / length) * half;
    vertices.push(
      current.x + nx,
      elevation,
      current.z + nz,
      current.x - nx,
      elevation,
      current.z - nz,
    );
    if (i < points.length - 1) {
      const base = count * 2;
      indices.push(base, base + 1, base + 2, base + 1, base + 3, base + 2);
    }
    count += 1;
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  return geometry;
}

function polygonPathGeometry(points, elevation = 0) {
  if (points.length < 3) return null;
  const shape = new THREE.Shape(points.map((point) => new THREE.Vector2(point.x, -point.z)));
  const geometry = new THREE.ShapeGeometry(shape);
  geometry.rotateX(-Math.PI / 2);
  geometry.translate(0, elevation, 0);
  return geometry;
}

export function buildPaths(paths, projection, { mode = 'night' } = {}) {
  const group = new THREE.Group();
  group.name = 'OutdoorPaths';
  (paths ?? []).forEach((path, index) => {
    const geometry = path?.geometry;
    if (!geometry) return;
    const width = Math.max(1, Number(path.width_m) || 2.4);
    const elevation = 0.06;
    let meshGeometry = null;
    if (geometry.type === 'LineString' && Array.isArray(geometry.coordinates)) {
      const points = geometry.coordinates
        .map(([lon, lat]) => {
          const point = projection.project(lon, lat);
          return { x: point.x, z: point.z };
        })
        .filter((point) => Number.isFinite(point.x) && Number.isFinite(point.z));
      meshGeometry = pathRibbon(points, width, elevation);
    } else if (geometry.type === 'Polygon') {
      const { polygons } = extractGeoJsonPolygons(geometry);
      const outer = polygons[0]?.[0] ?? [];
      const points = outer.map(([lon, lat]) => {
        const point = projection.project(lon, lat);
        return { x: point.x, z: point.z };
      });
      meshGeometry = polygonPathGeometry(points, elevation);
    }
    if (!meshGeometry) return;
    const material = new THREE.MeshStandardMaterial({
      color: PATH_COLORS[path.kind] ?? PATH_COLORS.unknown,
      roughness: 0.9,
      metalness: 0,
      side: THREE.DoubleSide,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
      transparent: true,
      opacity: mode === 'night' ? 0.8 : 0.9,
    });
    const mesh = new THREE.Mesh(meshGeometry, material);
    mesh.name = `Path_${path.id ?? index}`;
    mesh.receiveShadow = true;
    mesh.userData = {
      layer: 'paths',
      source_status: path.status ?? 'unknown',
      path_id: path.id ?? `path-${index}`,
    };
    group.add(mesh);
  });
  return group;
}

export function terrainBoundsFromSamples(terrain, projection) {
  const samples = (terrain?.samples ?? []).filter(
    (sample) => isFiniteNumber(sample.lon) && isFiniteNumber(sample.lat),
  );
  if (!samples.length) return null;
  return geometryBounds([
    samples.map((sample) => {
      const point = projection.project(sample.lon, sample.lat);
      return { x: point.x, z: point.z };
    }),
  ]);
}

export function updateTerrainTheme(group, mode) {
  const theme = THEME[mode] ?? THEME.night;
  group?.traverse?.((object) => {
    if (!object.isMesh) return;
    if (object.name === 'GroundPlane') {
      object.material.color.setHex(theme.ground);
    }
    if (object.name === 'TerrainSurface') {
      object.material.color.setHex(mode === 'night' ? 0x334044 : 0x7f8d8c);
    }
    if (object.name.startsWith('Path_')) {
      object.material.opacity = mode === 'night' ? 0.8 : 0.9;
    }
  });
}
