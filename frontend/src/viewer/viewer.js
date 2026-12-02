import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import {
  cameraFrameForBounds,
  createCamera,
  fitCameraToBounds,
  updateCameraAspect,
} from './camera.js';
import { createControls } from './controls.js';
import { LightingRig } from './lighting.js';
import {
  applyTheme,
  createContentRoot,
  createRenderer,
  createScene,
  disposeObject,
  removeChildren,
} from './scene.js';
import {
  buildPaths,
  buildTerrainMesh,
  createAxes,
  createGrid,
  createGround,
  updateTerrainTheme,
} from './terrain.js';
import {
  buildFallbackCampus,
  createLabelSprite,
  createMaterialPalette,
  disposePalette,
  updateFallbackTheme,
} from './fallback_geometry.js';
import { deriveBounds, deriveOrigin, geometryBounds, isFiniteNumber, LocalProjection } from '../lib/geo.js';

const INTERIOR_LAYERS = new Set(['interiors']);
const BUILDING_LAYERS = new Set(['walls', 'roof', 'windows', 'doors', 'interiors', 'labels']);
const KNOWN_LAYERS = new Set(['walls', 'roof', 'windows', 'doors', 'interiors', 'labels', 'terrain', 'paths']);

function parseBuildingId(name = '') {
  const match = /^Building_(.+?)(?:\.\d+)?$/.exec(name);
  return match ? match[1] : null;
}

function parseFloorLevel(name = '') {
  const match = /^(?:Floor|Level)_(-?\d+)/.exec(name);
  return match ? Number(match[1]) : null;
}

function inferLayer(name = '') {
  const prefix = String(name).toLowerCase();
  if (prefix.startsWith('wall') || prefix.startsWith('shell')) return 'walls';
  if (prefix.startsWith('roof')) return 'roof';
  if (prefix.startsWith('window')) return 'windows';
  if (prefix.startsWith('door')) return 'doors';
  if (prefix.startsWith('interior') || prefix.startsWith('floor_') || prefix.startsWith('room_') || prefix.startsWith('corridor')) {
    return 'interiors';
  }
  if (prefix.startsWith('label') || prefix.startsWith('roomlabel')) return 'labels';
  if (prefix.startsWith('terrain') || prefix.startsWith('ground')) return 'terrain';
  if (prefix.startsWith('path')) return 'paths';
  return null;
}

function isMeshObject(object) {
  return Boolean(object?.isMesh || object?.isSprite || object?.isLine);
}

export class GeoTwinViewer {
  constructor(container, {
    onSelect = () => {},
    onModelLoaded = () => {},
    onError = () => {},
    onFps = () => {},
    onThemeChange = () => {},
    onLayerChange = () => {},
    onFullscreenChange = () => {},
  } = {}) {
    if (!container) throw new Error('GeoTwinViewer requires a container element.');
    this.container = container;
    this.callbacks = { onSelect, onModelLoaded, onError, onFps, onThemeChange, onLayerChange, onFullscreenChange };
    this.mode = 'day';
    this.modelType = null;
    this.metadata = null;
    this.homeBounds = null;
    this.selectedBuildingId = null;
    this.floorLevel = 'all';
    this.projection = new LocalProjection({ lat: 0, lon: 0 });
    this.environmentData = null;
    this.loaded = false;
    this.loading = false;
    this.destroyed = false;
    this.entries = [];
    this.floorGroups = [];
    this.buildingRecords = new Map();
    this.roomLabels = [];
    this.highlightRestores = [];
    this.selectionHelper = null;
    this.cameraTween = null;
    this.layerState = {
      buildings: true,
      walls: true,
      roof: true,
      windows: true,
      doors: true,
      interiors: false,
      labels: true,
      terrain: true,
      paths: true,
      grid: true,
    };
    this._fpsFrames = 0;
    this._fpsLast = 0;
    this._lastInteraction = 0;
    this._pointerDown = null;

    this.renderer = createRenderer(container, {
      onContextLost: () => {
        this.callbacks.onError('WebGL context was lost. Reload the viewer to restore the 3D scene.');
      },
    });
    this.scene = createScene();
    this.camera = createCamera(container);
    this.controls = createControls(this.camera, this.renderer.domElement);
    this.lighting = new LightingRig(this.scene, { mode: this.mode });
    const content = createContentRoot(this.scene);
    this.contentRoot = content.root;
    this.layers = content.layers;
    this.loader = new GLTFLoader();

    this._bindEvents();
    this._buildPlaceholderEnvironment();
    this._applyTheme();
    this._startLoop();
  }

  _bindEvents() {
    this._onPointerDown = (event) => {
      if (event.button !== 0 && event.pointerType === 'mouse') return;
      this._pointerDown = { x: event.clientX, y: event.clientY, time: performance.now() };
    };
    this._onPointerUp = (event) => {
      if (!this._pointerDown) return;
      const dx = event.clientX - this._pointerDown.x;
      const dy = event.clientY - this._pointerDown.y;
      const elapsed = performance.now() - this._pointerDown.time;
      this._pointerDown = null;
      if (Math.hypot(dx, dy) <= 5 && elapsed < 700) {
        this._handleClick(event);
      }
    };
    this._onPointerMove = (event) => {
      if (event.buttons) return;
      const hit = this._raycast(event);
      this.renderer.domElement.style.cursor = hit ? 'pointer' : 'grab';
    };
    this._onResize = () => this.resize();
    this.renderer.domElement.addEventListener('pointerdown', this._onPointerDown);
    this.renderer.domElement.addEventListener('pointerup', this._onPointerUp);
    this.renderer.domElement.addEventListener('pointermove', this._onPointerMove);
    this.renderer.domElement.addEventListener('pointerleave', () => {
      this.renderer.domElement.style.cursor = 'grab';
    });
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => this.resize());
      this.resizeObserver.observe(this.container);
    } else {
      globalThis.addEventListener?.('resize', this._onResize);
    }
    this._onFullscreen = () => {
      this.callbacks.onFullscreenChange(Boolean(document.fullscreenElement));
      requestAnimationFrame(() => this.resize());
    };
    document.addEventListener('fullscreenchange', this._onFullscreen);
  }

  _startLoop() {
    this._lastFrame = performance.now();
    const loop = (time) => {
      if (this.destroyed) return;
      this._raf = requestAnimationFrame(loop);
      this._updateCameraTween(time);
      this.controls.update();
      this._updateCompass();
      this._updateLabelScales();
      this.renderer.render(this.scene, this.camera);
      this._fpsFrames += 1;
      if (time - this._fpsLast > 650) {
        const fps = Math.round((this._fpsFrames * 1000) / (time - this._fpsLast));
        this._fpsFrames = 0;
        this._fpsLast = time;
        this.callbacks.onFps(fps);
      }
    };
    this._raf = requestAnimationFrame(loop);
  }

  _updateLabelScales() {
    const heightPx = Math.max(1, this.renderer.domElement.clientHeight || 1);
    const tanHalfFov = Math.tan(THREE.MathUtils.degToRad((this.camera.fov || 42) / 2));
    const narrow = (this.renderer.domElement.clientWidth || 1440) < 720;
    const selectedBuilding = this.selectedBuildingId;
    for (const entry of this.entries) {
      const label = entry.object;
      if (!label?.isSprite || entry.layer !== 'labels') continue;
      if (!label.userData.room_label) {
        // Ten labels cannot be legible at a phone-width overview. Show the
        // selected building's label after framing; the hierarchy still lists
        // every building while nothing is selected.
        label.visible =
          label.userData.base_visible !== false &&
          (!narrow || Boolean(selectedBuilding && label.userData.building_id === selectedBuilding));
      }
      if (!label.visible) continue;
      if (!label.userData.label_aspect) {
        label.userData.label_aspect = Math.abs(label.scale.x / label.scale.y) || 4;
      }
      const pixelHeight = label.userData.room_label ? 18 : narrow ? 20 : 26;
      const distance = this.camera.position.distanceTo(label.position);
      const worldHeight = (2 * distance * tanHalfFov * pixelHeight) / heightPx;
      const aspect = label.userData.label_aspect;
      label.scale.set(Math.max(0.4, worldHeight * aspect), Math.max(0.4, worldHeight), 1);
    }
  }

  _updateCompass() {
    const needle = this.container.closest('.viewport-panel')?.querySelector('.compass-needle');
    if (!needle) return;
    const direction = new THREE.Vector3();
    this.camera.getWorldDirection(direction);
    const bearing = Math.atan2(direction.x, direction.z);
    needle.style.transform = `rotate(${bearing}rad)`;
  }

  _buildPlaceholderEnvironment(bounds = { minX: -110, maxX: 110, minZ: -110, maxZ: 110, width: 220, depth: 220 }) {
    this._clearEnvironment();
    const ground = createGround(bounds, { mode: this.mode, padding: 70 });
    const grid = createGrid(bounds, { mode: this.mode });
    this.layers.terrain.add(ground);
    this.layers.grid.add(grid, createAxes(18));
    this._applyTheme();
  }

  _clearEnvironment() {
    removeChildren(this.layers.terrain);
    removeChildren(this.layers.paths);
    removeChildren(this.layers.grid);
  }

  _applyTheme() {
    applyTheme(this.scene, this.renderer, this.mode, this.layers.grid.children.find((child) => child.isGridHelper));
    updateTerrainTheme(this.layers.terrain, this.mode);
    updateFallbackTheme(this.layers.model, this.mode);
  }

  setDayNight(mode) {
    this.mode = mode === 'day' ? 'day' : 'night';
    this.lighting.setMode(this.mode);
    this._applyTheme();
    this.callbacks.onThemeChange(this.mode);
  }

  get modeName() {
    return this.mode;
  }

  resize() {
    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    if (!width || !height) return;
    this.renderer.setPixelRatio(Math.min(globalThis.devicePixelRatio || 1, 2));
    this.renderer.setSize(width, height, false);
    updateCameraAspect(this.camera, this.container);
  }

  async loadGLB(url, {
    metadata = null,
    environment = null,
    onProgress = () => {},
    fit = true,
    skipEnvironment = false,
  } = {}) {
    if (!url) throw new Error('No GLB URL was provided.');
    this.loading = true;
    this.callbacks.onError(null);
    const started = performance.now();
    try {
      const gltf = await new Promise((resolve, reject) => {
        this.loader.load(
          url,
          resolve,
          (event) => {
            const percent = event.total ? Math.round((event.loaded / event.total) * 100) : 0;
            onProgress({ percent, loaded: event.loaded, total: event.total });
          },
          (error) => reject(new Error(error?.message || 'GLB failed to load.')),
        );
      });
      if (this.destroyed) return null;
      this.clearModel({ keepEnvironment: true });
      const root = gltf.scene;
      root.name = 'GLBModel';
      if (metadata) this.metadata = metadata;
      this._prepareLoadedRoot(root);
      this._addMetadataLabels(root);
      this.layers.model.add(root);
      this._registerContent(root);
      this.modelType = 'glb';
      this.loaded = true;
      const modelBounds = this._computeModelBounds(root);
      if (!modelBounds || modelBounds.isEmpty()) throw new Error('The GLB contains no visible geometry.');
      const buildingBounds = this._computeBuildingBounds();
      this.homeBounds = buildingBounds && !buildingBounds.isEmpty() ? buildingBounds : modelBounds;
      this.lighting.fitToBounds(this.homeBounds);
      if (environment) {
        this.setEnvironment({
          ...environment,
          bounds: environment.bounds ?? this._localBoundsObject(this.homeBounds),
          skipTerrain: environment.skipTerrain ?? skipEnvironment,
        });
      } else if (metadata && !skipEnvironment) {
        this.setEnvironmentFromMetadata(metadata);
      }
      if (fit) this.resetCamera({ immediate: true });
      this.applyLayerVisibility();
      this.callbacks.onModelLoaded({
        bounds: this.homeBounds,
        metadata: this.metadata,
        modelType: 'glb',
        loadMs: Math.round(performance.now() - started),
      });
      return { gltf, bounds: this.homeBounds };
    } catch (error) {
      this.callbacks.onError(error?.message || 'Could not load the 3D model.');
      throw error;
    } finally {
      this.loading = false;
    }
  }

  loadFallback(dataset, { fit = true, metadata = null } = {}) {
    this.callbacks.onError(null);
    const buildings = dataset?.buildings ?? [];
    const origin = dataset?.origin ?? deriveOrigin(buildings, dataset?.location ?? {});
    this.projection = new LocalProjection(origin);
    this.clearModel({ keepEnvironment: true });
    const campus = buildFallbackCampus(dataset, { mode: this.mode });
    this.layers.model.add(campus);
    this.metadata = metadata ?? dataset?.metadata ?? dataset;
    this._registerContent(campus);
    this.modelType = 'fallback';
    this.loaded = true;
    const bounds = this._computeModelBounds(campus);
    if (!bounds || bounds.isEmpty()) {
      const error = new Error('No valid building footprints were available to generate geometry.');
      this.callbacks.onError(error.message);
      throw error;
    }
    this.homeBounds = bounds;
    this.lighting.fitToBounds(bounds);
    this.setEnvironment({
      origin,
      terrain: dataset?.terrain ?? null,
      paths: dataset?.paths ?? [],
      bounds: campus.userData.campusBounds ?? this._localBoundsObject(bounds),
    });
    if (fit) this.resetCamera({ immediate: true });
    this.applyLayerVisibility();
    this.callbacks.onModelLoaded({
      bounds,
      metadata: this.metadata,
      modelType: 'fallback',
      warnings: campus.userData.warnings ?? [],
    });
    return { bounds, warnings: campus.userData.warnings ?? [] };
  }

  _prepareLoadedRoot(root) {
    root.traverse((object) => {
      if (object.isMesh) {
        object.castShadow = true;
        object.receiveShadow = true;
        const materials = Array.isArray(object.material) ? object.material : [object.material];
        materials.filter(Boolean).forEach((material) => {
          if ('envMapIntensity' in material) material.envMapIntensity = 0.9;
          material.needsUpdate = true;
        });
      }
      if (object.isSprite) {
        object.renderOrder = 40;
      }
    });
  }

  _addMetadataLabels(root) {
    this.roomLabels = [];
    const metadata = this.metadata;
    if (!metadata || typeof document === 'undefined') return;
    for (const building of metadata.buildings ?? []) {
      const centroid = building.centroid;
      if (!building.has_geometry || !Array.isArray(centroid) || centroid.length < 3) continue;
      const tone = ['documented', 'surveyed', 'verified'].includes(building.geometry_status)
        ? 'verified'
        : ['missing', 'unknown'].includes(building.geometry_status)
          ? 'unknown'
          : 'estimated';
      const floors = building.floors_documented ?? building.floors_total;
      const label = createLabelSprite(building.name ?? building.id, {
        subtext: `${building.geometry_status ?? 'unknown'}${floors ? ` · ${floors} floors` : ''}`,
        tone,
        compact: true,
        scale: 2.6,
      });
      label.name = `Label_${building.id}`;
      label.position.set(
        centroid[0],
        Math.max(centroid[1] + (Number(building.height_m) || 0) / 2 + 3.5, 5),
        centroid[2],
      );
      label.userData = { layer: 'labels', building_id: building.id, label_type: 'building' };
      root.add(label);
      for (const floor of building.floors ?? []) {
        if (!floor.authorized) continue;
        for (const room of floor.rooms ?? []) {
          if (!Array.isArray(room.centroid) || room.centroid.length < 3) continue;
          const roomLabel = createLabelSprite(room.name ?? room.id, {
            subtext: `L${floor.level} · ${room.type ?? 'room'}`,
            tone: 'verified',
            compact: true,
            scale: 1.05,
          });
          roomLabel.name = `RoomLabel_${room.id}`;
          roomLabel.position.set(room.centroid[0], room.centroid[1] + 1.1, room.centroid[2]);
          roomLabel.userData = {
            layer: 'labels',
            building_id: building.id,
            floor_level: floor.level,
            label_type: 'room',
            room_label: true,
          };
          root.add(roomLabel);
          this.roomLabels.push(roomLabel);
        }
      }
    }
  }

  _resolveInfo(object, parentInfo) {
    let buildingId =
      object.userData?.building_id ??
      object.userData?.buildingId ??
      parseBuildingId(object.name) ??
      parentInfo?.buildingId ??
      null;
    if (!buildingId && object.userData?.model_type === 'building' && object.name) {
      buildingId = object.name;
    }
    let floorLevel =
      (Number.isFinite(Number(object.userData?.floor_level))
        ? Number(object.userData.floor_level)
        : null) ?? parseFloorLevel(object.name);
    if (floorLevel === null && parentInfo?.floorLevel !== null && parentInfo?.floorLevel !== undefined) {
      floorLevel = parentInfo.floorLevel;
    }
    let layer =
      (KNOWN_LAYERS.has(object.userData?.layer) ? object.userData.layer : null) ??
      inferLayer(object.name) ??
      parentInfo?.layer ??
      null;
    if (!layer && buildingId && (object.isMesh || object.isLine)) layer = 'walls';
    if (object.isSprite) layer = 'labels';
    const inFloorGroup = floorLevel !== null || Boolean(parentInfo?.inFloorGroup);
    return { buildingId, floorLevel, layer, inFloorGroup };
  }

  _registerContent(root) {
    this.entries = [];
    this.floorGroups = [];
    this.buildingRecords.clear();
    const infoByObject = new WeakMap();
    const ensureRecord = (id, object) => {
      if (!this.buildingRecords.has(id)) {
        this.buildingRecords.set(id, {
          id,
          object: null,
          meshes: [],
          nodes: [],
          bounds: new THREE.Box3(),
        });
      }
      const record = this.buildingRecords.get(id);
      record.nodes.push(object);
      if (object.name === `Building_${id}` || object.name?.startsWith('Building_')) {
        record.object = object;
      }
      return record;
    };

    root.traverse((object) => {
      const info = this._resolveInfo(object, infoByObject.get(object.parent));
      infoByObject.set(object, info);
      if (info.layer && !object.userData.layer) object.userData.layer = info.layer;
      if (info.buildingId) object.userData.building_id = info.buildingId;
      if (info.floorLevel !== null) object.userData.floor_level = info.floorLevel;
      const record = info.buildingId ? ensureRecord(info.buildingId, object) : null;
      if (record && isMeshObject(object)) record.meshes.push(object);
      if (info.inFloorGroup && !this.floorGroups.some((entry) => entry.object === object)) {
        const group = object;
        if (info.floorLevel !== null) {
          this.floorGroups.push({ object: group, level: info.floorLevel, buildingId: info.buildingId });
        }
      }
      if (info.layer || info.floorLevel !== null || info.buildingId) {
        this.entries.push({
          object,
          layer: info.layer,
          buildingId: info.buildingId,
          floorLevel: info.floorLevel,
          inFloorGroup: info.inFloorGroup,
          selectable: Boolean(info.buildingId && isMeshObject(object)),
        });
      }
    });

    for (const record of this.buildingRecords.values()) {
      const box = new THREE.Box3();
      record.meshes.filter((mesh) => !mesh.isSprite).forEach((mesh) => {
        const meshBox = new THREE.Box3().setFromObject(mesh);
        if (!meshBox.isEmpty()) box.union(meshBox);
      });
      if (box.isEmpty() && record.object) box.setFromObject(record.object);
      record.bounds = box;
      if (record.object) record.object.userData.building_id = record.id;
      record.meshes.forEach((mesh) => {
        mesh.userData.building_id = record.id;
      });
    }
    if (this.metadata?.buildings && !this.buildingRecords.size) {
      // A valid GLB without semantic metadata still loads; it just cannot be selected by building.
      this.callbacks.onError('Model loaded, but building identifiers are missing from the export.');
    }
  }

  _computeModelBounds(root) {
    const bounds = new THREE.Box3().setFromObject(root);
    return bounds;
  }

  _computeBuildingBounds() {
    const bounds = new THREE.Box3();
    for (const entry of this.entries) {
      if (!entry.selectable || !entry.object?.isMesh || entry.layer === 'labels') continue;
      const box = new THREE.Box3().setFromObject(entry.object);
      if (!box.isEmpty()) bounds.union(box);
    }
    return bounds;
  }

  _localBoundsObject(box) {
    if (!box || box.isEmpty()) return null;
    return {
      minX: box.min.x,
      maxX: box.max.x,
      minZ: box.min.z,
      maxZ: box.max.z,
      minY: box.min.y,
      maxY: box.max.y,
      width: box.max.x - box.min.x,
      depth: box.max.z - box.min.z,
    };
  }

  setEnvironment({
    origin,
    terrain = null,
    paths = [],
    bounds = null,
    metadata = null,
    skipTerrain = false,
    skipPaths = false,
  } = {}) {
    const originValue =
      origin ??
      metadata?.coordinate_system?.origin ??
      metadata?.origin ??
      this.metadata?.coordinate_system?.origin ??
      this.metadata?.origin;
    if (originValue && isFiniteNumber(originValue.lat) && isFiniteNumber(originValue.lon)) {
      this.projection = new LocalProjection(originValue);
    }
    const modelLocalBounds =
      bounds ??
      (this.homeBounds
        ? this._localBoundsObject(this.homeBounds)
        : { minX: -100, maxX: 100, minZ: -100, maxZ: 100, width: 200, depth: 200 });
    this._clearEnvironment();
    const ground = createGround(modelLocalBounds, { mode: this.mode });
    this.layers.terrain.add(ground);
    if (!skipTerrain && (terrain?.samples?.length || isFiniteNumber(terrain?.elevation_m))) {
      const mesh = buildTerrainMesh(modelLocalBounds, terrain, this.projection, { mode: this.mode });
      if (mesh) this.layers.terrain.add(mesh);
    }
    if (!skipPaths && paths?.length) {
      this.layers.paths.add(buildPaths(paths, this.projection, { mode: this.mode }));
    }
    const grid = createGrid(modelLocalBounds, { mode: this.mode });
    this.layers.grid.add(grid, createAxes(24));
    this.layerState.grid = this.layers.grid.visible;
    this.applyLayerVisibility();
    this._applyTheme();
    this.environmentData = { origin: originValue, terrain, paths, bounds: modelLocalBounds };
  }

  setEnvironmentFromMetadata(metadata) {
    if (!metadata) return;
    const coordinateOrigin = metadata.coordinate_system?.origin ?? metadata.origin;
    const included = new Set(metadata.included_layers ?? []);
    this.setEnvironment({
      origin: coordinateOrigin,
      terrain: metadata.terrain ?? metadata.environment?.terrain ?? null,
      paths: metadata.paths ?? metadata.environment?.paths ?? [],
      metadata,
      skipTerrain: included.has('terrain'),
      skipPaths: included.has('paths'),
    });
  }

  _raycast(event) {
    if (!this.loaded) return null;
    const rect = this.renderer.domElement.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const pointer = new THREE.Vector2(
      ((event.clientX - rect.left) / rect.width) * 2 - 1,
      -((event.clientY - rect.top) / rect.height) * 2 + 1,
    );
    this.raycaster ??= new THREE.Raycaster();
    this.raycaster.setFromCamera(pointer, this.camera);
    const candidates = this.entries.filter((entry) => entry.selectable).map((entry) => entry.object);
    const intersections = this.raycaster.intersectObjects(candidates, false);
    for (const intersection of intersections) {
      let object = intersection.object;
      while (object && object !== this.contentRoot) {
        const info = this._findInfo(object);
        if (info?.buildingId) {
          return { object: intersection.object, buildingId: info.buildingId, distance: intersection.distance };
        }
        object = object.parent;
      }
    }
    return null;
  }

  _findInfo(object) {
    if (!this._infoByObject) {
      this._infoByObject = new WeakMap();
      this.entries.forEach((entry) => this._infoByObject.set(entry.object, entry));
    }
    return this._infoByObject.get(object);
  }

  _handleClick(event) {
    const hit = this._raycast(event);
    if (hit) {
      this.selectBuilding(hit.buildingId, { emit: true });
    } else {
      this.selectBuilding(null, { emit: true });
    }
  }

  selectBuilding(id, { focus = false, emit = true } = {}) {
    if (this.selectedBuildingId === id) {
      if (focus && id) this.focusBuilding(id);
      return;
    }
    this._clearHighlight();
    this.selectedBuildingId = id || null;
    if (id) {
      const record = this.buildingRecords.get(id);
      if (record) {
        this._highlightRecord(record);
        if (focus) this.focusBuilding(id);
      }
    }
    if (emit) this.callbacks.onSelect(id || null, this.getBuildingSummary(id));
  }

  _highlightRecord(record) {
    const highlightColor = new THREE.Color(0x1d5c55);
    for (const mesh of record.meshes) {
      if (!mesh.material) continue;
      const originals = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      const clones = originals.map((material) => {
        const clone = material.clone();
        if (clone.emissive) {
          clone.emissive.copy(highlightColor);
          clone.emissiveIntensity = 0.45;
        }
        clone.needsUpdate = true;
        return clone;
      });
      this.highlightRestores.push({ mesh, originals });
      mesh.material = Array.isArray(mesh.material) ? clones : clones[0];
    }
    if (!record.bounds.isEmpty()) {
      const helper = new THREE.Box3Helper(record.bounds.clone().expandByScalar(0.6), 0x5eead4);
      helper.name = 'SelectionBounds';
      helper.material.transparent = true;
      helper.material.opacity = 0.6;
      helper.material.depthWrite = false;
      this.selectionHelper = helper;
      this.layers.selection.add(helper);
    }
  }

  _clearHighlight() {
    for (const { mesh, originals } of this.highlightRestores) {
      const current = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      current.forEach((material) => material?.dispose?.());
      mesh.material = Array.isArray(originals) ? originals : originals[0];
    }
    this.highlightRestores = [];
    if (this.selectionHelper) {
      this.layers.selection.remove(this.selectionHelper);
      this.selectionHelper.geometry?.dispose?.();
      this.selectionHelper.material?.dispose?.();
      this.selectionHelper = null;
    }
  }

  focusBuilding(id) {
    const record = this.buildingRecords.get(id);
    if (!record?.bounds || record.bounds.isEmpty()) return false;
    const direction = this.camera.position.clone().sub(this.controls.target).normalize();
    if (direction.y < 0.24) direction.setY(0.24).normalize();
    const frame = cameraFrameForBounds(record.bounds, {
      padding: 1.18,
      aspect: this.camera.aspect,
      fovDeg: this.camera.fov,
      direction,
    });
    this._tweenCamera(frame.position, frame.target, 620);
    return true;
  }

  getBuildingSummary(id) {
    const record = id ? this.buildingRecords.get(id) : null;
    if (!record) return null;
    const center = record.bounds.isEmpty() ? new THREE.Vector3() : record.bounds.getCenter(new THREE.Vector3());
    return {
      id,
      meshCount: record.meshes.length,
      bounds: record.bounds.isEmpty()
        ? null
        : {
            width: record.bounds.max.x - record.bounds.min.x,
            depth: record.bounds.max.z - record.bounds.min.z,
            height: record.bounds.max.y - record.bounds.min.y,
          },
      center: { x: center.x, y: center.y, z: center.z },
    };
  }

  setFloor(level) {
    this.floorLevel = level === 'all' || level === null ? 'all' : Number(level);
    this.applyLayerVisibility();
  }

  getFloor() {
    return this.floorLevel;
  }

  setLayer(layer, visible) {
    if (!(layer in this.layerState)) return;
    this.layerState[layer] = Boolean(visible);
    if (layer === 'terrain') this.layers.terrain.visible = Boolean(visible);
    if (layer === 'paths') this.layers.paths.visible = Boolean(visible);
    if (layer === 'grid') this.layers.grid.visible = Boolean(visible);
    if (layer === 'buildings') this.layers.model.visible = Boolean(visible);
    if (layer === 'labels') {
      // Labels are also filtered below; this ensures detached labels hide too.
    }
    this.applyLayerVisibility();
    this.callbacks.onLayerChange(this.getLayerState());
  }

  toggleLayer(layer) {
    this.setLayer(layer, !this.layerState[layer]);
  }

  setViewMode(mode) {
    if (mode === 'interior') {
      this.layerState.walls = false;
      this.layerState.roof = false;
      this.layerState.windows = false;
      this.layerState.doors = false;
      this.layerState.interiors = true;
      this.layerState.labels = true;
    } else {
      this.layerState.walls = true;
      this.layerState.roof = true;
      this.layerState.windows = true;
      this.layerState.doors = true;
      this.layerState.interiors = false;
      this.layerState.labels = true;
    }
    this.applyLayerVisibility();
    this.callbacks.onLayerChange(this.getLayerState());
  }

  applyLayerVisibility() {
    this.layers.terrain.visible = this.layerState.terrain;
    this.layers.paths.visible = this.layerState.paths;
    this.layers.grid.visible = this.layerState.grid;
    this.layers.model.visible = this.layerState.buildings;

    for (const entry of this.entries) {
      const { object, layer, floorLevel, inFloorGroup } = entry;
      let visible = true;
      if (layer && layer in this.layerState && BUILDING_LAYERS.has(layer)) {
        visible = this.layerState[layer];
      }
      if (this.floorLevel !== 'all' && inFloorGroup && floorLevel !== null) {
        visible = visible && floorLevel === this.floorLevel;
      }
      object.visible = visible;
      if (object.isSprite) object.userData.base_visible = visible;
    }
    for (const label of this.roomLabels) {
      const floorLevel = Number(label.userData.floor_level);
      label.visible =
        this.layerState.labels &&
        this.layerState.interiors &&
        (this.floorLevel === 'all' || !Number.isFinite(floorLevel) || floorLevel === this.floorLevel);
    }
  }

  getLayerState() {
    return { ...this.layerState };
  }

  resetCamera({ immediate = false } = {}) {
    if (!this.homeBounds) {
      this._tweenCamera(
        new THREE.Vector3(180, 130, 180),
        new THREE.Vector3(0, 0, 0),
        immediate ? 0 : 650,
      );
      return;
    }
    const frameOptions = { padding: 1.08, aspect: this.camera.aspect, fovDeg: this.camera.fov };
    const frame = cameraFrameForBounds(this.homeBounds, frameOptions);
    if (immediate) {
      fitCameraToBounds(this.camera, this.controls, this.homeBounds, frameOptions);
      this.camera.position.copy(frame.position);
      this.controls.target.copy(frame.target);
      this.controls.update();
      this.lighting.fitToBounds(this.homeBounds);
    } else {
      this._tweenCamera(frame.position, frame.target, 680);
    }
  }

  _tweenCamera(position, target, duration = 600) {
    if (!duration) {
      this.camera.position.copy(position);
      this.controls.target.copy(target);
      this.controls.update();
      this.cameraTween = null;
      return;
    }
    this.cameraTween = {
      fromPosition: this.camera.position.clone(),
      toPosition: position.clone(),
      fromTarget: this.controls.target.clone(),
      toTarget: target.clone(),
      started: performance.now(),
      duration,
    };
  }

  _updateCameraTween(time) {
    if (!this.cameraTween) return;
    const { started, duration, fromPosition, toPosition, fromTarget, toTarget } = this.cameraTween;
    const progress = Math.min(1, (time - started) / duration);
    const eased = 1 - (1 - progress) ** 3;
    this.camera.position.lerpVectors(fromPosition, toPosition, eased);
    this.controls.target.lerpVectors(fromTarget, toTarget, eased);
    if (progress >= 1) this.cameraTween = null;
  }

  fitAll({ immediate = false } = {}) {
    this.resetCamera({ immediate });
  }

  async toggleFullscreen() {
    try {
      if (!document.fullscreenElement) {
        await this.container.closest('.viewport-panel')?.requestFullscreen?.();
      } else {
        await document.exitFullscreen?.();
      }
      return Boolean(document.fullscreenElement);
    } catch (error) {
      this.callbacks.onError?.(`Fullscreen is unavailable: ${error?.message ?? 'request rejected'}`);
      return false;
    }
  }

  clearModel({ keepEnvironment = false } = {}) {
    this._clearHighlight();
    this._infoByObject = null;
    removeChildren(this.layers.model);
    this.entries = [];
    this.floorGroups = [];
    this.buildingRecords.clear();
    this.roomLabels = [];
    this.selectedBuildingId = null;
    this.homeBounds = null;
    this.loaded = false;
    this.modelType = null;
    if (!keepEnvironment) this._buildPlaceholderEnvironment();
  }

  dispose() {
    this.destroyed = true;
    cancelAnimationFrame?.(this._raf);
    this.resizeObserver?.disconnect?.();
    globalThis.removeEventListener?.('resize', this._onResize);
    document.removeEventListener('fullscreenchange', this._onFullscreen);
    this.renderer.domElement.removeEventListener('pointerdown', this._onPointerDown);
    this.renderer.domElement.removeEventListener('pointerup', this._onPointerUp);
    this.renderer.domElement.removeEventListener('pointermove', this._onPointerMove);
    this._clearHighlight();
    this.clearModel();
    disposePalette(this.layers.model?.userData?.palette);
    this.lighting.dispose();
    this.controls.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
    this.scene.clear();
  }

  getMetadata() {
    return this.metadata;
  }

  getSelectedBuildingId() {
    return this.selectedBuildingId;
  }

  getModelBounds() {
    return this.homeBounds;
  }

  getCameraInfo() {
    return {
      position: this.camera.position.toArray(),
      target: this.controls.target.toArray(),
    };
  }
}
