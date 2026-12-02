import * as THREE from 'three';
import {
  deriveOrigin,
  geometryBounds,
  isFiniteNumber,
  LocalProjection,
  projectFootprint,
  ringCentroid,
  signedRingArea,
} from '../lib/geo.js';
import { normaliseBuilding, normaliseFloor } from '../lib/contracts.js';

const WALL_HEIGHT_FALLBACK = 3.3;
const DEFAULT_BUILDING_HEIGHT = 12;
const ROOM_COLORS = {
  room: 0x5b8fa3,
  office: 0x547a95,
  classroom: 0x5d8b90,
  laboratory: 0x6e7a9f,
  library: 0x8373a0,
  corridor: 0x7b8a8f,
  lobby: 0x678a86,
  auditorium: 0x8f766f,
  service: 0x62686a,
  unknown: 0x59666b,
};

const STATUS_COLORS = {
  documented: { wall: 0xbed0cd, roof: 0x3d4d50, trim: 0xdfe9e5 },
  surveyed: { wall: 0xc8d8d4, roof: 0x37474b, trim: 0xe9f0ec },
  estimated: { wall: 0xb6a58a, roof: 0x4d4740, trim: 0xd8c9b2 },
  incomplete: { wall: 0xa68f80, roof: 0x443b36, trim: 0xcdb4a2 },
  missing: { wall: 0x6f7779, roof: 0x33393a, trim: 0x8b9394 },
  unknown: { wall: 0x7e898b, roof: 0x363e40, trim: 0x9aa3a3 },
};

export function createMaterialPalette({ mode = 'night' } = {}) {
  const night = mode === 'night';
  return {
    glass: new THREE.MeshStandardMaterial({
      color: night ? 0x5f8b9d : 0x7ea5b2,
      roughness: 0.16,
      metalness: 0.38,
      transparent: true,
      opacity: night ? 0.72 : 0.82,
      envMapIntensity: 1.1,
    }),
    door: new THREE.MeshStandardMaterial({
      color: 0x2c3a3c,
      roughness: 0.44,
      metalness: 0.32,
    }),
    path: new THREE.MeshStandardMaterial({
      color: 0x7b8587,
      roughness: 0.94,
      metalness: 0,
    }),
    interiorFloor: new THREE.MeshStandardMaterial({
      color: night ? 0x59676a : 0x8b9695,
      roughness: 0.9,
      metalness: 0,
      transparent: true,
      opacity: 0.88,
      side: THREE.DoubleSide,
    }),
    interiorWall: new THREE.MeshStandardMaterial({
      color: night ? 0x9ca8a6 : 0xd6dcda,
      roughness: 0.82,
      metalness: 0,
      transparent: true,
      opacity: 0.66,
      side: THREE.DoubleSide,
    }),
    room: new THREE.MeshStandardMaterial({
      color: 0x5b8fa3,
      roughness: 0.8,
      metalness: 0,
      transparent: true,
      opacity: 0.35,
      side: THREE.DoubleSide,
      depthWrite: false,
    }),
    edge: new THREE.LineBasicMaterial({
      color: 0x6ee7d8,
      transparent: true,
      opacity: 0.5,
    }),
    label: null,
    buildingMaterials: {},
  };
}

function materialForStatus(palette, status) {
  const key = STATUS_COLORS[status] ? status : 'unknown';
  if (!palette.buildingMaterials[key]) {
    const colors = STATUS_COLORS[key];
    palette.buildingMaterials[key] = {
      wall: new THREE.MeshStandardMaterial({
        color: colors.wall,
        roughness: 0.78,
        metalness: 0.06,
      }),
      roof: new THREE.MeshStandardMaterial({
        color: colors.roof,
        roughness: 0.72,
        metalness: 0.12,
      }),
      trim: new THREE.MeshStandardMaterial({
        color: colors.trim,
        roughness: 0.66,
        metalness: 0.08,
      }),
    };
  }
  return palette.buildingMaterials[key];
}

function shapeFromRing(ring) {
  return new THREE.Shape(ring.map((point) => new THREE.Vector2(point.x, -point.z)));
}

function addHoles(shape, rings) {
  rings.slice(1).forEach((hole) => {
    shape.holes.push(new THREE.Path(hole.map((point) => new THREE.Vector2(point.x, -point.z))));
  });
}

function eachOuterEdge(ring) {
  const centroid = ringCentroid(ring);
  const area = signedRingArea(ring);
  const orientation = area >= 0 ? 1 : -1;
  return ring.map((a, index) => {
    const b = ring[(index + 1) % ring.length];
    const dx = b.x - a.x;
    const dz = b.z - a.z;
    const length = Math.hypot(dx, dz);
    const mid = { x: (a.x + b.x) / 2, z: (a.z + b.z) / 2 };
    let nx = (-dz / (length || 1)) * orientation;
    let nz = (dx / (length || 1)) * orientation;
    if ((mid.x - centroid.x) * nx + (mid.z - centroid.z) * nz < 0) {
      nx *= -1;
      nz *= -1;
    }
    return { a, b, mid, dx, dz, length, nx, nz, index };
  });
}

function estimatedHeight(building) {
  if (isFiniteNumber(building.height) && building.height > 0) {
    return { value: building.height, estimated: building.heightEstimated };
  }
  const floors = building.floorsTotal ?? building.floorsDocumented;
  if (isFiniteNumber(floors) && floors > 0) {
    return {
      value: floors * (building.floorHeight ?? WALL_HEIGHT_FALLBACK),
      estimated: true,
    };
  }
  return { value: DEFAULT_BUILDING_HEIGHT, estimated: true };
}

function floorElevation(building, floor, baseElevation, height) {
  if (isFiniteNumber(floor.elevation)) return floor.elevation;
  const floorHeight = building.floorHeight ?? height / Math.max(1, building.floorsTotal ?? 3);
  const normalizedLevel = floor.level >= 0 ? floor.level : 0;
  return baseElevation + normalizedLevel * floorHeight;
}

export function createLabelSprite(text, {
  subtext = '',
  tone = 'estimated',
  compact = false,
  scale = 1,
} = {}) {
  if (typeof document === 'undefined') return new THREE.Group();
  const canvas = document.createElement('canvas');
  canvas.width = compact ? 512 : 768;
  canvas.height = compact ? 128 : 192;
  const context = canvas.getContext('2d');
  const color = tone === 'verified' ? '#b9f6e8' : tone === 'unknown' ? '#c7cdd0' : '#f3d9ae';
  const border = tone === 'verified' ? 'rgba(94,234,212,.55)' : tone === 'unknown' ? 'rgba(190,200,205,.4)' : 'rgba(245,199,123,.55)';
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = 'rgba(7, 14, 18, .82)';
  const radius = compact ? 16 : 20;
  const width = canvas.width - 10;
  const height = canvas.height - 10;
  context.beginPath();
  context.roundRect(5, 5, width, height, radius);
  context.fill();
  context.lineWidth = 2;
  context.strokeStyle = border;
  context.stroke();
  context.fillStyle = color;
  context.font = `${compact ? 600 : 700} ${compact ? 34 : 44}px "Inter", "Segoe UI", sans-serif`;
  context.textBaseline = 'middle';
  context.fillText(String(text).slice(0, compact ? 30 : 34), 28, compact ? 54 : 70);
  if (subtext) {
    context.fillStyle = 'rgba(230, 239, 240, .68)';
    context.font = `500 ${compact ? 22 : 26}px "IBM Plex Mono", monospace`;
    context.fillText(String(subtext).toUpperCase().slice(0, 42), 28, compact ? 94 : 126);
  }
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.minFilter = THREE.LinearFilter;
  texture.magFilter = THREE.LinearFilter;
  const material = new THREE.SpriteMaterial({
    map: texture,
    transparent: true,
    depthTest: false,
    depthWrite: false,
  });
  const sprite = new THREE.Sprite(material);
  const aspect = canvas.width / canvas.height;
  const labelHeight = (compact ? 5 : 7) * scale;
  sprite.scale.set(labelHeight * aspect, labelHeight, 1);
  sprite.renderOrder = 30;
  return sprite;
}

function createWindows(building, polygons, height, baseElevation, palette) {
  const group = new THREE.Group();
  group.name = `Windows_${building.id}`;
  group.userData = { layer: 'windows', building_id: building.id };
  const windowMeta = building.windows;
  const allowed = windowMeta?.enabled !== false;
  const canEstimate = building.geometryStatus !== 'documented';
  const hasWindowData = windowMeta && windowMeta.status && windowMeta.status !== 'unknown';
  if (!allowed || (!hasWindowData && !canEstimate)) return group;

  const width = Math.max(0.5, Number(windowMeta?.width_m) || 1.25);
  const winHeight = Math.max(0.5, Number(windowMeta?.height_m) || 1.35);
  const sill = Math.max(0.3, Number(windowMeta?.sill_height_m) || 1.15);
  const spacing = Math.max(width + 1.2, Number(windowMeta?.spacing_m) || 4.3);
  const floorHeight = building.floorHeight ?? WALL_HEIGHT_FALLBACK;
  const floors = Math.max(
    1,
    Math.round(height / Math.max(2.2, floorHeight)) || building.floorsTotal || 1,
  );
  const frameMaterial = new THREE.MeshStandardMaterial({
    color: 0x1b272a,
    roughness: 0.5,
    metalness: 0.35,
  });
  const transforms = [];
  const temp = new THREE.Object3D();

  for (const polygon of polygons) {
    for (const edge of eachOuterEdge(polygon.rings[0])) {
      if (edge.length < width * 1.6) continue;
      const count = Math.max(1, Math.floor((edge.length - width) / spacing));
      const spacingActual = edge.length / (count + 1);
      for (let floor = 0; floor < floors; floor += 1) {
        const y = baseElevation + floor * floorHeight + sill + winHeight / 2;
        if (y + winHeight / 2 > baseElevation + height) continue;
        for (let i = 1; i <= count; i += 1) {
          const t = (spacingActual * i) / edge.length;
          const x = edge.a.x + edge.dx * t + edge.nx * 0.09;
          const z = edge.a.z + edge.dz * t + edge.nz * 0.09;
          temp.position.set(x, y, z);
          temp.rotation.set(0, Math.atan2(edge.nx, edge.nz), 0);
          temp.updateMatrix();
          transforms.push({
            matrix: temp.matrix.clone(),
            paneMatrix: temp.matrix
              .clone()
              .multiply(new THREE.Matrix4().makeTranslation(0, 0, 0.055)),
          });
        }
      }
    }
  }

  if (!transforms.length) return group;
  const frames = new THREE.InstancedMesh(
    new THREE.BoxGeometry(width + 0.16, winHeight + 0.16, 0.09),
    frameMaterial,
    transforms.length,
  );
  frames.name = `WindowFrames_${building.id}`;
  frames.userData.layer = 'windows';
  frames.castShadow = false;
  frames.receiveShadow = true;
  const panes = new THREE.InstancedMesh(
    new THREE.PlaneGeometry(width, winHeight),
    palette.glass,
    transforms.length,
  );
  panes.name = `WindowPanes_${building.id}`;
  panes.userData.layer = 'windows';
  transforms.forEach(({ matrix, paneMatrix }, index) => {
    frames.setMatrixAt(index, matrix);
    panes.setMatrixAt(index, paneMatrix);
  });
  frames.instanceMatrix.needsUpdate = true;
  panes.instanceMatrix.needsUpdate = true;
  group.add(frames, panes);
  group.userData.windowCount = transforms.length;
  group.userData.status = windowMeta?.status ?? (canEstimate ? 'estimated' : 'unknown');
  return group;
}

function createDoor(building, polygons, baseElevation) {
  const group = new THREE.Group();
  group.name = `Doors_${building.id}`;
  group.userData = { layer: 'doors', building_id: building.id };
  const doorMeta = building.doors?.entrance;
  const canEstimate = building.geometryStatus !== 'documented';
  if (!doorMeta && !canEstimate) return group;
  const width = Math.max(1, Number(doorMeta?.width_m) || 1.8);
  const height = 2.5;
  let best = null;
  for (const polygon of polygons) {
    for (const edge of eachOuterEdge(polygon.rings[0])) {
      if (!best || edge.length > best.length) best = edge;
    }
  }
  if (!best) return group;
  const preferredWall = Number.isInteger(doorMeta?.wall_index)
    ? polygons[0]?.rings[0] && eachOuterEdge(polygons[0].rings[0])[doorMeta.wall_index]
    : null;
  const edge = preferredWall ?? best;
  const t = Math.min(0.9, Math.max(0.1, Number(doorMeta?.position) || 0.5));
  const x = edge.a.x + edge.dx * t + edge.nx * 0.12;
  const z = edge.a.z + edge.dz * t + edge.nz * 0.12;
  const material = new THREE.MeshStandardMaterial({
    color: 0x233134,
    roughness: 0.34,
    metalness: 0.24,
    transparent: true,
    opacity: 0.95,
  });
  const door = new THREE.Mesh(new THREE.BoxGeometry(width, height, 0.18), material);
  door.position.set(x, baseElevation + height / 2, z);
  door.rotation.y = Math.atan2(edge.nx, edge.nz);
  door.userData.layer = 'doors';
  group.add(door);
  return group;
}

function roomRings(room, projection) {
  const polygon = room.polygon;
  if (!polygon) return [];
  if (polygon.type === 'Polygon' || polygon.type === 'MultiPolygon') {
    return projectFootprint(polygon, projection).polygons;
  }
  if (Array.isArray(polygon) && polygon.length >= 3) {
    const points = polygon
      .map((point) => {
        if (Array.isArray(point)) {
          if (Math.abs(point[0]) <= 180 && Math.abs(point[1]) <= 90) {
            const projected = projection.project(point[0], point[1]);
            return { x: projected.x, z: projected.z };
          }
          return { x: point[0], z: point[1] };
        }
        return { x: point.x, z: point.z };
      })
      .filter((point) => isFiniteNumber(point.x) && isFiniteNumber(point.z));
    return points.length >= 3 ? [{ rings: [points] }] : [];
  }
  return [];
}

function buildFloorInterior(building, floor, projection, palette, baseElevation, height, modelScale) {
  const group = new THREE.Group();
  group.name = `Floor_${floor.level}_${building.id}`;
  group.userData = {
    layer: 'interiors',
    building_id: building.id,
    floor_level: floor.level,
    plan_status: floor.planStatus,
  };
  const elevation = floorElevation(building, floor, baseElevation, height);
  const roomMaterial = palette.room.clone();
  const roomEdges = new THREE.LineBasicMaterial({
    color: 0x8fe9dd,
    transparent: true,
    opacity: 0.42,
  });

  (floor.rooms ?? []).forEach((room) => {
    if (room.sensitive) return;
    const polygons = roomRings(room, projection);
    for (const polygon of polygons) {
      const shape = shapeFromRing(polygon.rings[0]);
      addHoles(shape, polygon.rings);
      const geometry = new THREE.ShapeGeometry(shape);
      geometry.rotateX(-Math.PI / 2);
      const material = roomMaterial.clone();
      material.color.setHex(ROOM_COLORS[room.type] ?? ROOM_COLORS.room);
      const mesh = new THREE.Mesh(geometry, material);
      mesh.position.y = elevation + 0.09;
      mesh.name = `Room_${room.id}`;
      mesh.userData = {
        layer: 'interiors',
        floor_level: floor.level,
        room_id: room.id,
        room_name: room.name,
      };
      group.add(mesh);

      const points = polygon.rings[0].map((point) => new THREE.Vector3(point.x, elevation + 0.11, point.z));
      points.push(points[0].clone());
      const outline = new THREE.Line(new THREE.BufferGeometry().setFromPoints(points), roomEdges);
      outline.userData.layer = 'interiors';
      group.add(outline);

      if (room.name && modelScale > 0) {
        const label = createLabelSprite(room.name, {
          subtext: `${room.type} · L${floor.level}`,
          tone: floor.planStatus === 'authorized' ? 'verified' : 'estimated',
          compact: true,
          scale: Math.max(0.55, modelScale * 0.55),
        });
        label.position.set(polygon.centroid.x, elevation + 2.4, polygon.centroid.z);
        label.userData.layer = 'labels';
        group.add(label);
      }
    }
  });

  (floor.corridors ?? []).forEach((corridor) => {
    const polygons = roomRings(corridor, projection);
    for (const polygon of polygons) {
      const shape = shapeFromRing(polygon.rings[0]);
      addHoles(shape, polygon.rings);
      const geometry = new THREE.ShapeGeometry(shape);
      geometry.rotateX(-Math.PI / 2);
      const material = roomMaterial.clone();
      material.color.setHex(ROOM_COLORS.corridor);
      material.opacity = 0.42;
      const mesh = new THREE.Mesh(geometry, material);
      mesh.position.y = elevation + 0.07;
      mesh.name = `Corridor_${corridor.id}`;
      mesh.userData = { layer: 'interiors', floor_level: floor.level };
      group.add(mesh);
    }
  });

  return group;
}

export function createBuildingObject(buildingInput, {
  projection,
  palette,
  mode = 'night',
  modelScale = 1,
} = {}) {
  const building = buildingInput.raw ? buildingInput : normaliseBuilding(buildingInput);
  if (!building) return { object: null, warnings: ['Invalid building metadata was skipped.'] };
  const warnings = [];
  const projected = projectFootprint(
    building.footprint,
    projection,
    building.coordinateSystem === 'local' ? 'local' : 'wgs84',
  );
  warnings.push(...projected.warnings);
  if (!projected.polygons.length) {
    return {
      object: null,
      warnings: [...warnings, `${building.name}: no valid footprint; no geometry generated.`],
    };
  }
  const heightInfo = estimatedHeight(building);
  if (heightInfo.estimated) {
    warnings.push(
      `${building.name}: height is estimated (${heightInfo.value.toFixed(1)} m), not surveyed.`,
    );
  }
  const baseElevation = isFiniteNumber(building.elevation) ? building.elevation : 0;
  const height = heightInfo.value;
  const statusMaterials = materialForStatus(palette, building.geometryStatus);

  const group = new THREE.Group();
  group.name = `Building_${building.id}`;
  group.userData = {
    building_id: building.id,
    building_name: building.name,
    geometry_status: building.geometryStatus,
    confidence: building.confidence,
    source_status: building.geometryStatus,
    layer: 'buildings',
    height_m: height,
    height_estimated: heightInfo.estimated,
  };

  const wallGroup = new THREE.Group();
  wallGroup.name = `Walls_${building.id}`;
  wallGroup.userData.layer = 'walls';
  for (const polygon of projected.polygons) {
    const shape = shapeFromRing(polygon.rings[0]);
    addHoles(shape, polygon.rings);
    const geometry = new THREE.ExtrudeGeometry(shape, {
      depth: height,
      bevelEnabled: false,
      steps: 1,
      curveSegments: 1,
    });
    geometry.rotateX(-Math.PI / 2);
    const mesh = new THREE.Mesh(geometry, [statusMaterials.roof, statusMaterials.wall]);
    mesh.name = `Shell_${building.id}`;
    mesh.position.y = baseElevation;
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    mesh.userData.layer = 'walls';
    wallGroup.add(mesh);
  }
  group.add(wallGroup);

  const roofGroup = new THREE.Group();
  roofGroup.name = `Roof_${building.id}`;
  roofGroup.userData.layer = 'roof';
  for (const polygon of projected.polygons) {
    const shape = shapeFromRing(polygon.rings[0]);
    addHoles(shape, polygon.rings);
    const roofGeometry = new THREE.ShapeGeometry(shape, 1);
    roofGeometry.rotateX(-Math.PI / 2);
    const roof = new THREE.Mesh(roofGeometry, statusMaterials.roof);
    roof.name = `RoofSlab_${building.id}`;
    roof.position.y = baseElevation + height + 0.06;
    roof.receiveShadow = true;
    roof.castShadow = true;
    roof.userData.layer = 'roof';
    roofGroup.add(roof);
    const outlinePoints = polygon.rings[0].map(
      (point) => new THREE.Vector3(point.x, baseElevation + height + 0.14, point.z),
    );
    outlinePoints.push(outlinePoints[0].clone());
    const line = new THREE.Line(
      new THREE.BufferGeometry().setFromPoints(outlinePoints),
      new THREE.LineBasicMaterial({ color: statusMaterials.trim.color, transparent: true, opacity: 0.55 }),
    );
    roofGroup.add(line);
  }
  group.add(roofGroup);

  const windows = createWindows(building, projected.polygons, height, baseElevation, palette);
  group.add(windows);
  group.add(createDoor(building, projected.polygons, baseElevation));

  const interiorGroup = new THREE.Group();
  interiorGroup.name = `Interiors_${building.id}`;
  interiorGroup.userData = { layer: 'interiors', building_id: building.id };
  if (building.interiorAuthorized) {
    for (const floor of building.floors) {
      if (!['authorized', 'documented'].includes(floor.planStatus)) {
        warnings.push(`${building.name} ${floor.name}: plan status ${floor.planStatus}; interior not generated.`);
        continue;
      }
      const floorGroup = buildFloorInterior(
        building,
        floor,
        projection,
        palette,
        baseElevation,
        height,
        modelScale,
      );
      if (floorGroup.children.length) interiorGroup.add(floorGroup);
    }
  } else if (building.floors.some((floor) => floor.rooms.length || floor.corridors.length)) {
    warnings.push(`${building.name}: interior documentation has no authorization; rooms were not generated.`);
  }
  group.add(interiorGroup);

  const allRings = projected.polygons.flatMap((polygon) => polygon.rings);
  const bounds = geometryBounds(allRings);
  const centroid = ringCentroid(projected.polygons[0].rings[0]);
  const label = createLabelSprite(building.name, {
    subtext: `${building.geometryStatus} · ${height.toFixed(0)} m`,
    tone: building.geometryStatus === 'documented' || building.geometryStatus === 'surveyed'
      ? 'verified'
      : 'estimated',
    scale: Math.max(0.8, Math.min(1.8, modelScale)),
  });
  label.name = `Label_${building.id}`;
  label.position.set(centroid.x, baseElevation + height + 7, centroid.z);
  label.userData = { layer: 'labels', building_id: building.id };
  group.add(label);

  group.userData.bounds = {
    minX: bounds.minX,
    maxX: bounds.maxX,
    minZ: bounds.minZ,
    maxZ: bounds.maxZ,
    minY: baseElevation,
    maxY: baseElevation + height,
  };
  group.userData.centroid = { x: centroid.x, y: baseElevation + height / 2, z: centroid.z };
  group.userData.floors = building.floors;
  return { object: group, warnings };
}

export function buildFallbackCampus(data, { mode = 'night' } = {}) {
  const buildings = (data.buildings ?? [])
    .map((building, index) => (building?.raw ? building : normaliseBuilding(building, index)))
    .filter(Boolean);
  const origin = data.origin ?? deriveOrigin(buildings, data.location ?? {});
  const projection = new LocalProjection(origin);
  const palette = createMaterialPalette({ mode });
  const root = new THREE.Group();
  root.name = 'FallbackCampus';
  const warnings = [];
  const bounds = {
    minX: Number.POSITIVE_INFINITY,
    maxX: Number.NEGATIVE_INFINITY,
    minZ: Number.POSITIVE_INFINITY,
    maxZ: Number.NEGATIVE_INFINITY,
  };
  let count = 0;
  let maxHeight = 20;
  for (const building of buildings) {
    const created = createBuildingObject(building, {
      projection,
      palette,
      mode,
      modelScale: 1,
    });
    warnings.push(...created.warnings);
    if (!created.object) continue;
    root.add(created.object);
    count += 1;
    const b = created.object.userData.bounds;
    bounds.minX = Math.min(bounds.minX, b.minX);
    bounds.maxX = Math.max(bounds.maxX, b.maxX);
    bounds.minZ = Math.min(bounds.minZ, b.minZ);
    bounds.maxZ = Math.max(bounds.maxZ, b.maxZ);
    maxHeight = Math.max(maxHeight, b.maxY);
  }
  const campusBounds = Number.isFinite(bounds.minX)
    ? {
        ...bounds,
        width: bounds.maxX - bounds.minX,
        depth: bounds.maxZ - bounds.minZ,
      }
    : { minX: -50, maxX: 50, minZ: -50, maxZ: 50, width: 100, depth: 100 };
  root.userData = {
    origin,
    projection,
    campusBounds,
    maxHeight,
    buildingCount: count,
    warnings,
    palette,
  };
  return root;
}

export function collectBuildingObjects(root) {
  const buildings = new Map();
  root?.traverse?.((object) => {
    const id = object.userData?.building_id;
    if (id && object.name.startsWith('Building_')) buildings.set(id, object);
  });
  return buildings;
}

export function updateFallbackTheme(root, mode) {
  if (!root) return;
  root.traverse((object) => {
    if (!object.isMesh) return;
    const layer = object.userData?.layer;
    if (layer === 'windows' && object.material?.color) {
      object.material.color.setHex(mode === 'night' ? 0x5f8b9d : 0x7ea5b2);
    }
  });
}

export function disposePalette(palette) {
  if (!palette) return;
  const seen = new Set();
  Object.values(palette).forEach((value) => {
    if (!value || typeof value !== 'object' || seen.has(value)) return;
    seen.add(value);
    value.dispose?.();
  });
  Object.values(palette.buildingMaterials ?? {}).forEach((set) => {
    Object.values(set).forEach((material) => material.dispose?.());
  });
}
