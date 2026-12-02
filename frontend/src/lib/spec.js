/**
 * Build viewer metadata from Agent 1's geometry specification.
 *
 * Agent 1 publishes `geometry.json` (ENU footprints and provenance) but no
 * Agent 2 metadata document. The viewer needs building centroids, names and
 * provenance to place labels and selection targets next to the uploaded GLB.
 * Nothing is invented here: missing heights and floor counts stay null.
 */
import { asNumber, asString, normaliseBuilding } from './contracts.js';

function ringBounds(rings) {
  const points = (rings ?? []).flat();
  const xs = points.map((point) => asNumber(point?.[0], null)).filter((value) => value !== null);
  const zs = points.map((point) => asNumber(point?.[1], null)).filter((value) => value !== null);
  if (!xs.length || !zs.length) return null;
  return {
    minX: Math.min(...xs),
    maxX: Math.max(...xs),
    minZ: Math.min(...zs),
    maxZ: Math.max(...zs),
  };
}

function isPosition(value) {
  return (
    Array.isArray(value) &&
    value.length >= 2 &&
    !Array.isArray(value[0]) &&
    !Array.isArray(value[1]) &&
    Number.isFinite(Number(value[0])) &&
    Number.isFinite(Number(value[1]))
  );
}

function toRings(rings) {
  return (Array.isArray(rings) ? rings : [])
    .map((ring) =>
      (Array.isArray(ring) ? ring : [])
        .filter(isPosition)
        .map((point) => [Number(point[0]), -Number(point[1]) || 0]),
    )
    .filter((ring) => ring.length >= 3);
}

/** Convert Agent 1's ENU ``[east, north]`` footprint to local GeoJSON (z = south). */
export function localFootprintFromEnu(footprintEnu) {
  if (!Array.isArray(footprintEnu) || !footprintEnu.length) return null;
  if (isPosition(footprintEnu[0])) {
    const rings = toRings([footprintEnu]);
    return rings.length ? { type: 'Polygon', coordinates: rings } : null;
  }
  if (isPosition(footprintEnu[0]?.[0])) {
    const rings = toRings(footprintEnu);
    return rings.length ? { type: 'Polygon', coordinates: rings } : null;
  }
  const polygons = (footprintEnu ?? []).map(toRings).filter((polygon) => polygon.length);
  return polygons.length ? { type: 'MultiPolygon', coordinates: polygons } : null;
}

function enuToLocalFootprint(footprintEnu) {
  const footprint = localFootprintFromEnu(footprintEnu);
  if (!footprint) return [];
  return footprint.type === 'Polygon' ? [footprint.coordinates] : footprint.coordinates;
}

function centroidFromLocal(polygons) {
  const outer = polygons?.[0]?.[0];
  const box = ringBounds(polygons?.[0] ?? []);
  if (!outer || !box) return null;
  return [(box.minX + box.maxX) / 2, 0, (box.minZ + box.maxZ) / 2];
}

export function metadataFromGeometrySpec(spec) {
  if (!spec || typeof spec !== 'object') return null;
  const origin = spec.crs?.origin ?? spec.origin ?? null;
  const buildings = (Array.isArray(spec.buildings) ? spec.buildings : [])
    .map((building, index) => {
      if (!building || typeof building !== 'object') return null;
      const footprintLocal = enuToLocalFootprint(building.footprint_enu);
      const buildingId = asString(building.building_id ?? building.id, `building-${index + 1}`);
      const height = asNumber(
        building.height_meters ?? building.estimated_height_meters ?? building.height_m,
        null,
      );
      const floorStatus = asString(building.floor_status, 'unknown').toLowerCase();
      const floors = asNumber(building.floors, null);
      const normalised = normaliseBuilding(
        {
          ...building,
          building_id: buildingId,
          geometry_status: footprintLocal.length ? 'estimated' : 'missing',
          height_meters: height,
          height_estimated: building.height_meters == null && height !== null,
          floors_documented: ['verified', 'documented'].includes(floorStatus) ? floors : null,
        },
        index,
      );
      return {
        id: buildingId,
        name: normalised?.name ?? buildingId,
        geometry_status: normalised?.geometryStatus ?? 'unknown',
        height_m: height,
        height_estimated: normalised?.heightEstimated ?? false,
        floors_total: floors,
        floors_documented: normalised?.floorsDocumented ?? null,
        confidence: normalised?.confidence ?? null,
        footprint: building.footprint_geojson ?? null,
        footprint_local: footprintLocal,
        centroid: centroidFromLocal(footprintLocal),
        has_geometry: footprintLocal.length > 0,
        warnings: normalised?.warnings ?? [],
      };
    })
    .filter(Boolean);

  return {
    schema_version: 'agent2-viewer-metadata-1',
    model_id: spec.model_id ?? null,
    project_id: spec.project_id ?? null,
    coordinate_system: {
      type: 'local-enu',
      origin: origin
        ? {
            lat: asNumber(origin.lat ?? origin.latitude, null),
            lon: asNumber(origin.lon ?? origin.longitude, null),
          }
        : null,
      axes: { x: 'east', y: 'up', z: 'south' },
      units: 'metres',
    },
    location: {
      name: asString(spec.location?.name, ''),
      display_name: asString(spec.location?.display_name, ''),
      lat: asNumber(spec.location?.latitude ?? spec.location?.lat, null),
      lon: asNumber(spec.location?.longitude ?? spec.location?.lon, null),
    },
    buildings,
    included_layers: [],
    terrain: null,
    paths: [],
    sources: [],
    warnings: Array.isArray(spec.warnings) ? spec.warnings.map(String) : [],
  };
}
