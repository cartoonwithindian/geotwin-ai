/**
 * Contract normalisers.
 *
 * These do not invent data: they only adapt harmless naming differences to one
 * internal shape. Missing values stay null/unknown and propagate to the UI as
 * warnings.
 */

export const PROGRESS_STEPS = Object.freeze([
  { id: 'location_identified', label: 'Location identified', detail: 'Place and context resolved' },
  { id: 'research_complete', label: 'Research complete', detail: 'Sources collected and scored' },
  { id: 'geo_data_loaded', label: 'Geographic data loaded', detail: 'Footprints and terrain checked' },
  { id: 'buildings_identified', label: 'Buildings identified', detail: 'Campus hierarchy assembled' },
  { id: 'geometry_generating', label: 'Geometry generated', detail: 'Walls, roofs and levels built' },
  { id: 'model_exported', label: 'Model exported', detail: 'GLB and metadata validated' },
  { id: 'model_loaded', label: 'Model loaded', detail: 'Interactive twin is ready' },
]);

const STAGE_ALIASES = new Map([
  ['created', 'queued'],
  ['pending', 'queued'],
  ['location', 'location_identified'],
  ['location_started', 'location_identified'],
  ['location_resolved', 'location_identified'],
  ['location_found', 'location_identified'],
  ['geospatial', 'geo_data_loaded'],
  ['web_research', 'research_complete'],
  ['research_started', 'research_started'],
  ['research_completed', 'research_complete'],
  ['research_done', 'research_complete'],
  ['geo_loaded', 'geo_data_loaded'],
  ['geographic_data_loaded', 'geo_data_loaded'],
  ['buildings_found', 'buildings_identified'],
  ['buildings_identified', 'buildings_identified'],
  ['geometry', 'geometry_generating'],
  ['geometry_started', 'geometry_generating'],
  ['geometry_complete', 'geometry_generating'],
  ['geometry_generated', 'geometry_generating'],
  ['geometry_prepared', 'geometry_generating'],
  ['geometry_ready', 'model_exported'],
  ['exported', 'model_exported'],
  ['export_complete', 'model_exported'],
  ['model', 'geometry_generating'],
  ['model_queued', 'queued'],
  ['model_rendering', 'geometry_generating'],
  ['model_validating', 'model_exported'],
  ['model_completed', 'model_ready'],
  ['model_failed', 'failed'],
  ['research_failed', 'failed'],
  ['validating', 'model_exported'],
  ['validation', 'research_complete'],
  ['video', 'research_complete'],
  ['images', 'research_complete'],
  ['documents', 'research_complete'],
  ['ready', 'model_ready'],
  ['complete', 'model_ready'],
  ['completed', 'model_ready'],
  ['loaded', 'model_loaded'],
  ['done', 'model_loaded'],
  ['error', 'failed'],
  ['awaiting_worker', 'model_exported'],
]);

const STAGE_PERCENT = Object.freeze({
  queued: 2,
  location_identified: 14,
  research_started: 8,
  research_complete: 28,
  geo_data_loaded: 40,
  buildings_identified: 50,
  geometry_started: 58,
  geometry_generating: 66,
  model_exported: 88,
  model_ready: 94,
  model_loaded: 100,
  done: 100,
  failed: 0,
  warning: 0,
});

const TERMINAL_STAGES = new Set(['model_loaded', 'failed']);
const READY_JOB_STATUSES = new Set(['ready', 'partial']);

export const BUILDING_STATUS_PRIORITY = Object.freeze({
  missing: 0,
  unknown: 1,
  incomplete: 2,
  estimated: 3,
  documented: 4,
  surveyed: 5,
});

export function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

export function firstDefined(...values) {
  return values.find((value) => value !== undefined && value !== null);
}

export function asString(value, fallback = '') {
  return typeof value === 'string' && value.trim() ? value.trim() : fallback;
}

export function asNumber(value, fallback = null) {
  const number = typeof value === 'string' ? Number(value) : value;
  return typeof number === 'number' && Number.isFinite(number) ? number : fallback;
}

export function asBoolean(value, fallback = false) {
  return typeof value === 'boolean' ? value : fallback;
}

export function normalisePercent(value, fallback = 0) {
  const number = asNumber(value, null);
  if (number === null) return fallback;
  const percent = number > 0 && number <= 1 ? number * 100 : number;
  return Math.max(0, Math.min(100, Math.round(percent)));
}

export function normaliseStage(stage) {
  const raw = asString(stage).toLowerCase().replace(/\s+/g, '_').replace(/-/g, '_');
  if (!raw) return null;
  return STAGE_ALIASES.get(raw) ?? raw;
}

export function normaliseJobStatus(status) {
  const value = asString(status).toLowerCase();
  if (['queued', 'pending', 'created', 'preparing_geometry'].includes(value)) return 'queued';
  if (['running', 'processing', 'generating', 'in_progress', 'awaiting_worker', 'rendering', 'validating'].includes(value)) return 'running';
  if (['ready', 'complete', 'completed', 'success', 'succeeded'].includes(value)) return 'ready';
  if (['partial', 'partial_success'].includes(value)) return 'partial';
  if (['failed', 'error'].includes(value)) return 'failed';
  if (['cancelled', 'canceled'].includes(value)) return 'cancelled';
  return asString(value, 'queued');
}

export function isTerminalStage(stage) {
  return TERMINAL_STAGES.has(normaliseStage(stage));
}

export function isJobReady(job) {
  return job && READY_JOB_STATUSES.has(normaliseJobStatus(job.status));
}

export function stagePercent(stage, fallback = 0) {
  const normal = normaliseStage(stage);
  return normal ? STAGE_PERCENT[normal] ?? fallback : fallback;
}

export function defaultProgressMessage(stage) {
  const { id } = normaliseStep(stage);
  const messages = {
    queued: 'Queued for reconstruction',
    location_identified: 'Location identified and geocoded',
    research_started: 'Researching geographic and architectural context',
    research_complete: 'Research complete — sources scored',
    geo_data_loaded: 'Geographic data loaded',
    buildings_identified: 'Buildings identified',
    geometry_started: 'Geometry generation started',
    geometry_generating: 'Constructing walls, roofs and levels',
    model_exported: 'Model exported and validated',
    model_ready: 'Model ready — loading viewer assets',
    model_loaded: 'Model loaded',
    done: 'Complete',
    failed: 'Reconstruction failed',
    warning: 'Attention needed',
  };
  return messages[id] ?? 'Working…';
}

export function normaliseStep(stage) {
  const id = normaliseStage(stage) ?? 'queued';
  if (['model_ready'].includes(id)) {
    const base = PROGRESS_STEPS.find((step) => step.id === 'model_exported');
    return { ...base, id: 'model_ready', label: 'Model ready' };
  }
  if (['research_started', 'queued'].includes(id)) {
    return { id, label: id === 'queued' ? 'Queued' : 'Research started', detail: 'Preparing reconstruction' };
  }
  const found = PROGRESS_STEPS.find((step) => step.id === id);
  if (found) return found;
  if (['geometry_started'].includes(id)) return PROGRESS_STEPS[4];
  return { id, label: id.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()), detail: '' };
}

export function normaliseSource(source, index = 0) {
  if (!isRecord(source)) return null;
  const title = asString(source.title ?? source.name ?? source.label, 'Untitled source');
  return {
    id: asString(source.id, `source-${index}`),
    title,
    url: asString(source.url ?? source.href, ''),
    type: asString(source.type ?? source.provider, 'source'),
    retrievedAt: asString(source.retrieved_at ?? source.retrievedAt, ''),
    license: asString(source.license, ''),
    confidence: asNumber(source.confidence, null),
  };
}

export function normaliseSources(...collections) {
  const seen = new Set();
  const sources = [];
  collections.flat().forEach((source, index) => {
    const normal = normaliseSource(source, index);
    if (!normal) return;
    const key = normal.id || normal.url || normal.title;
    if (seen.has(key)) return;
    seen.add(key);
    sources.push(normal);
  });
  return sources;
}

function inferGeometryStatus(building) {
  const declared = asString(
    building.geometry_status ?? building.status ?? building.footprint_status,
  ).toLowerCase();
  if (['documented', 'surveyed', 'estimated', 'incomplete', 'missing', 'unknown'].includes(declared)) {
    return declared;
  }
  if (!building.footprint && !building.footprint_geojson && !building.footprint_enu) return 'missing';
  if (asBoolean(building.height_estimated)) return 'estimated';
  return asString(building.status, 'unknown').toLowerCase() || 'unknown';
}

export function normaliseBuilding(building, index = 0) {
  if (!isRecord(building)) return null;
  const id = asString(building.id ?? building.building_id, `building-${index + 1}`);
  const geometryStatus = inferGeometryStatus(building);
  const roofs = ['flat', 'gable', 'hip', 'shed', 'unknown'];
  const roofType = asString(building.roof_type ?? building.roof?.type, 'unknown').toLowerCase();
  const floorsSource = Array.isArray(building.floors) ? building.floors : [];
  const floors = floorsSource
    .map((floor, floorIndex) => normaliseFloor(floor, floorIndex))
    .filter(Boolean)
    .sort((a, b) => a.level - b.level);
  const authorization = isRecord(building.interior_authorization)
    ? building.interior_authorization
    : isRecord(building.interiorAuthorization)
      ? building.interiorAuthorization
      : null;
  const interiorSummary = isRecord(building.interior) ? building.interior : null;
  const interiorDocuments = Array.isArray(building.interior)
    ? building.interior.filter(isRecord).map((document) => ({
        documentId: asString(document.document_id, ''),
        filename: asString(document.filename, ''),
        placement: asString(document.placement, 'unplaced'),
        roomCount: Array.isArray(document.rooms) ? document.rooms.length : 0,
        corridorCount: Array.isArray(document.corridors) ? document.corridors.length : 0,
        warnings: Array.isArray(document.warnings) ? document.warnings.map(String) : [],
      }))
    : [];
  const floorInformation = isRecord(building.floor_information) ? building.floor_information : {};
  const heightInformation = isRecord(building.height_information) ? building.height_information : {};
  const floorsValue = asNumber(building.floors, null);
  const floorsDocumented =
    asNumber(
      building.floors_documented ?? building.documented_floors ?? building.levels?.documented,
      null,
    ) ?? (['verified', 'documented'].includes(asString(floorInformation.status, '').toLowerCase()) ? floorsValue : null);
  const floorsAuthorized = floors.some(
    (floor) =>
      floor.authorized &&
      Boolean(floor.documentRef) &&
      ['authorized', 'documented'].includes(floor.planStatus),
  );
  const interiorAuthorized =
    (isRecord(authorization) &&
      authorization.authorized === true &&
      (authorization.document_ref != null || authorization.document_url != null)) ||
    (interiorSummary?.authorized === true && floorsAuthorized);
  return {
    id,
    name: asString(building.name ?? building.label, `Building ${index + 1}`),
    footprint: building.footprint ?? building.footprint_geojson ?? null,
    footprintLocal: building.footprint_enu ?? null,
    coordinateSystem: asString(
      building.coordinate_system ?? (building.footprint_enu && !building.footprint && !building.footprint_geojson ? 'local' : 'wgs84'),
    ),
    geometryStatus,
    height: asNumber(building.height_m ?? building.height_meters ?? building.height ?? building.levels?.height_m, null),
    heightEstimated: asBoolean(
      building.height_estimated
        ?? (asString(heightInformation.status, '').toLowerCase() === 'estimated')
        ?? building.estimated,
    ),
    heightInformation,
    heightEstimationBasis: asString(building.height_estimation_basis, ''),
    floorsDocumented,
    floorsTotal: asNumber(building.floors_total ?? floorsValue ?? building.number_of_floors, null),
    floorHeight: asNumber(building.floor_height_m ?? building.floor_height, null),
    elevation: asNumber(building.elevation_m ?? building.base_elevation_m, null),
    yearBuilt: asNumber(building.year_built, null),
    roofType: roofs.includes(roofType) ? roofType : 'unknown',
    confidence: asNumber(building.confidence, geometryStatus === 'documented' ? null : 0.4),
    status: geometryStatus,
    warnings: Array.isArray(building.warnings) ? building.warnings.map(String) : [],
    sources: normaliseSources(building.sources ?? building.provenance?.sources ?? []),
    floors,
    windows: isRecord(building.windows) ? building.windows : null,
    doors: isRecord(building.doors) ? building.doors : null,
    interiorAuthorized,
    interiorDocuments,
    interiorAuthorization: isRecord(authorization)
      ? authorization
      : interiorAuthorized
        ? {
            authorized: true,
            document_ref:
              floors.find((floor) => floor.documentRef)?.documentRef ??
              interiorSummary?.document_ref ??
              null,
          }
        : null,
    raw: building,
  };
}

export function normaliseFloor(floor, index = 0) {
  if (!isRecord(floor)) return null;
  const level = asNumber(floor.level ?? floor.index ?? floor.floor, index);
  if (level === null) return null;
  const rooms = Array.isArray(floor.rooms) ? floor.rooms.filter(isRecord) : [];
  const corridors = Array.isArray(floor.corridors) ? floor.corridors.filter(isRecord) : [];
  return {
    id: asString(floor.id, `level-${level}`),
    level: Math.trunc(level),
    name: asString(floor.name ?? floor.label, `Level ${level}`),
    elevation: asNumber(floor.elevation_m, null),
    height: asNumber(floor.height_m, null),
    planStatus: asString(floor.plan_status ?? floor.status, 'unknown').toLowerCase(),
    authorized: asBoolean(floor.authorized),
    documentRef: asString(floor.document_ref ?? floor.document_url, '') || null,
    authorizedBy: asString(floor.authorized_by, '') || null,
    confidence: asNumber(floor.confidence, null),
    rooms: rooms.map((room, roomIndex) => ({
      id: asString(room.id, `room-${level}-${roomIndex}`),
      name: asString(room.name, 'Unnamed room'),
      type: asString(room.type, 'room'),
      sensitive: asBoolean(room.sensitive),
      polygon: room.polygon ?? null,
      label: room.label ?? null,
    })),
    corridors,
    raw: floor,
  };
}

export function getBuildings(payload) {
  if (!isRecord(payload)) return [];
  const candidates = [
    payload.buildings,
    payload.project?.buildings,
    payload.research?.buildings,
    payload.location_data?.buildings,
    payload.data?.buildings,
    payload.campus?.buildings,
  ];
  const buildings = candidates.find((value) => Array.isArray(value)) ?? [];
  return buildings
    .map((building, index) => normaliseBuilding(building, index))
    .filter(Boolean);
}

export function normaliseProject(payload) {
  const raw = isRecord(payload?.project) ? payload.project : isRecord(payload?.data) ? payload.data : payload;
  if (!isRecord(raw)) {
    return {
      id: null,
      location: { name: '' },
      confidence: null,
      sources: [],
      buildings: [],
      warnings: [],
      raw: payload,
    };
  }
  const locationRaw = isRecord(raw.location) ? raw.location : {};
  const buildings = getBuildings(raw);
  const sources = normaliseSources(
    raw.sources ?? [],
    raw.research?.sources ?? [],
    buildings.flatMap((building) => building.sources),
  );
  return {
    id: asString(raw.project_id ?? raw.id, ''),
    name: asString(raw.name, ''),
    status: asString(raw.status, ''),
    stage: asString(raw.stage, ''),
    progress: normalisePercent(raw.progress, 0),
    location: {
      name: asString(locationRaw.name ?? raw.location_name ?? raw.query ?? raw.name, 'Untitled location'),
      displayName: asString(locationRaw.display_name, ''),
      address: asString(locationRaw.address, ''),
      lat: asNumber(locationRaw.lat ?? locationRaw.latitude ?? raw.latitude, null),
      lon: asNumber(locationRaw.lon ?? locationRaw.longitude ?? raw.longitude, null),
      bbox: Array.isArray(locationRaw.bbox) ? locationRaw.bbox : null,
      elevation: asNumber(locationRaw.elevation_m, null),
      timezone: asString(locationRaw.timezone, ''),
    },
    confidence: asNumber(raw.confidence, null),
    sources,
    buildings,
    warnings: [
      ...(Array.isArray(raw.warnings) ? raw.warnings.map(String) : []),
      ...extractInteriorWarnings(buildings),
    ],
    modelJob: raw.model_job ?? raw.modelJob ?? raw.model ?? null,
    dataset: isRecord(raw.dataset) ? raw.dataset : null,
    origin: isRecord(raw.origin) ? raw.origin : null,
    terrain: raw.terrain ?? null,
    paths: Array.isArray(raw.paths) ? raw.paths : [],
    raw,
  };
}

function extractInteriorWarnings(buildings) {
  const warnings = [];
  for (const building of buildings) {
    const claimsInterior = building.raw?.interior || building.raw?.rooms?.length;
    if (claimsInterior && !building.interiorAuthorized) {
      warnings.push(
        `${building.name}: interior data was supplied without documented authorization and will not be generated.`,
      );
    }
  }
  return warnings;
}

export function normaliseModelJob(payload) {
  // Agent 1 uses ``model`` for the published GLB artifact, not for the job.
  // Only treat a nested object as the job when it has job identity/status.
  const modelCandidate = isRecord(payload?.model) ? payload.model : null;
  const modelIsJob =
    isRecord(modelCandidate) && Boolean(modelCandidate.model_id || modelCandidate.status);
  const raw = modelIsJob
    ? modelCandidate
    : isRecord(payload?.job)
      ? payload.job
      : isRecord(payload?.data?.model) && (payload.data.model.model_id || payload.data.model.status)
        ? payload.data.model
        : isRecord(payload?.data) && (payload.data.model_id || payload.data.status)
          ? payload.data
          : payload;
  if (!isRecord(raw)) {
    return {
      id: '',
      projectId: '',
      status: 'queued',
      progress: 0,
      glbUrl: null,
      gltfUrl: null,
      metadataUrl: null,
      geometryUrl: null,
      error: null,
      warnings: [],
      raw: payload,
    };
  }
  const assets = isRecord(raw.assets) ? raw.assets : isRecord(raw.files) ? raw.files : {};
  const generatedModel = isRecord(raw.model) ? raw.model : {};
  const errorRaw = raw.error;
  const error =
    typeof errorRaw === 'string'
      ? errorRaw
      : isRecord(errorRaw)
        ? asString(errorRaw.message ?? errorRaw.detail, 'Model generation failed')
        : null;
  return {
    id: asString(raw.model_id ?? raw.id, ''),
    projectId: asString(raw.project_id ?? raw.projectId, ''),
    status: normaliseJobStatus(raw.status ?? (error ? 'failed' : 'queued')),
    stage: normaliseStage(raw.stage),
    progress: normalisePercent(raw.progress ?? raw.percent ?? raw.progress_percent, 0),
    message: asString(raw.message, ''),
    glbUrl: asString(
      raw.glb_url
        ?? raw.glbUrl
        ?? raw.model_url
        ?? raw.modelUrl
        ?? generatedModel.url
        ?? generatedModel.glb_url
        ?? assets.glb
        ?? assets.glb_url,
      '',
    ) || null,
    gltfUrl: asString(raw.gltf_url ?? raw.gltfUrl ?? generatedModel.gltf_url ?? assets.gltf, '') || null,
    metadataUrl: asString(raw.metadata_url ?? raw.metadataUrl ?? generatedModel.metadata_url ?? assets.metadata, '') || null,
    geometryUrl: asString(
      raw.geometry_spec_url
        ?? raw.geometry_url
        ?? raw.geometryUrl
        ?? raw.spec_url
        ?? generatedModel.geometry_url
        ?? assets.geometry,
      '',
    ) || null,
    previewUrl: asString(raw.preview_url ?? raw.previewUrl, '') || null,
    buildingCount: asNumber(raw.building_count, null),
    floorsDocumented: asNumber(raw.floors_documented, null),
    validated: generatedModel.validated === true,
    warnings: Array.isArray(raw.warnings) ? raw.warnings.map(String) : [],
    error,
    createdAt: asString(raw.created_at, ''),
    updatedAt: asString(raw.updated_at, ''),
    raw,
  };
}

export function normaliseProgressEvent(payload, fallbackProjectId = '') {
  if (!isRecord(payload)) return null;
  const nested = isRecord(payload.data) && (payload.data.stage || payload.data.percent || payload.data.message)
    ? payload.data
    : {};
  const combined = { ...payload, ...nested };
  const type = asString(combined.type, 'progress').toLowerCase();
  let stage = STAGE_ALIASES.get(type) ?? normaliseStage(combined.stage ?? combined.step ?? combined.phase);
  if (!stage) {
    if (type === 'completed' || type === 'done') stage = 'model_ready';
    else if (type === 'failed' || type === 'error') stage = 'failed';
    else if (type === 'warning') stage = 'warning';
    else stage = 'queued';
  }
  const explicitStatus = asString(combined.status, '').toLowerCase();
  let status = explicitStatus;
  if (stage === 'failed') status = 'failed';
  else if (['model_ready', 'model_loaded', 'done'].includes(stage)) status = 'complete';
  else if (stage === 'warning') status = 'warning';
  else if (!status) status = 'running';
  const percent = normalisePercent(
    combined.percent ?? combined.progress ?? combined.percentage,
    stagePercent(stage, 0),
  );
  return {
    type,
    projectId: asString(combined.project_id ?? combined.projectId, fallbackProjectId),
    modelId: asString(combined.model_id ?? combined.modelId, ''),
    stage,
    status,
    message: asString(combined.message ?? combined.detail, defaultProgressMessage(stage)),
    percent,
    model: combined.model ? normaliseModelJob(combined.model) : null,
    sources: normaliseSources(combined.sources ?? []),
    data: isRecord(combined.data) ? combined.data : {},
    timestamp: asString(combined.timestamp ?? combined.created_at, ''),
    raw: payload,
  };
}

export function normaliseResearchReport(payload) {
  const raw = isRecord(payload?.research)
    ? payload.research
    : isRecord(payload?.report)
      ? payload.report
      : payload;
  if (!isRecord(raw)) {
    return { sources: [], claims: [], conflicts: [], missing: [], media: {}, confidence: null, warnings: [], disclaimer: '' };
  }
  const missing = (Array.isArray(raw.missing) ? raw.missing : [])
    .map((entry) =>
      typeof entry === 'string'
        ? { field: entry, importance: 'unknown' }
        : isRecord(entry)
          ? { field: asString(entry.field, ''), importance: asString(entry.importance, 'unknown') }
          : null,
    )
    .filter((entry) => entry?.field);
  return {
    projectId: asString(raw.project_id, ''),
    generatedAt: asString(raw.generated_at, ''),
    sources: normaliseSources(raw.sources ?? []),
    claims: Array.isArray(raw.claims) ? raw.claims : [],
    conflicts: Array.isArray(raw.conflicts) ? raw.conflicts : [],
    missing,
    media: isRecord(raw.media) ? raw.media : {},
    stats: isRecord(raw.stats) ? raw.stats : {},
    confidence: asNumber(raw.confidence, null),
    warnings: Array.isArray(raw.warnings) ? raw.warnings.map(String) : [],
    disclaimer: asString(raw.disclaimer, ''),
  };
}

export function floorSourceLabel(planStatus) {
  const labels = {
    authorized: 'AUTHORIZED',
    documented: 'DOCUMENTED',
    estimated: 'ESTIMATED',
    missing: 'NOT AVAILABLE',
    unknown: 'UNKNOWN',
  };
  return labels[asString(planStatus, 'unknown').toLowerCase()] ?? 'UNKNOWN';
}

export function confidenceLabel(confidence) {
  const value = asNumber(confidence, null);
  if (value === null) return 'Unscored';
  if (value >= 0.82) return 'High';
  if (value >= 0.58) return 'Moderate';
  if (value >= 0.32) return 'Low';
  return 'Very low';
}

export function confidenceTone(confidence) {
  const value = asNumber(confidence, null);
  if (value === null) return 'neutral';
  if (value >= 0.72) return 'good';
  if (value >= 0.42) return 'warn';
  return 'bad';
}

export function extractInitialJob(project) {
  if (!isRecord(project)) return null;
  const raw =
    project.modelJob ??
    project.raw?.model_job ??
    project.raw?.latest_model_job ??
    project.raw?.model;
  return raw ? normaliseModelJob(raw) : null;
}
