/**
 * Campus-scale geographic helpers.
 *
 * Coordinate convention used by the viewer and the Blender pipeline:
 *   x → east (metres)
 *   y → up / elevation (metres)
 *   z → south (metres)  (north is -z)
 *
 * This is a local ENU (east/north/up) frame, not Web Mercator. Longitude and
 * latitude are never treated as metres.
 */

export const WGS84_RADIUS_M = 6378137;
export const DEFAULT_ORIGIN = Object.freeze({ lat: 0, lon: 0 });
const DEG_TO_RAD = Math.PI / 180;
const RAD_TO_DEG = 180 / Math.PI;

export function isFiniteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

export function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

export function toRadians(degrees) {
  return degrees * DEG_TO_RAD;
}

export function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

export function haversineMeters(a, b) {
  if (!isRecord(a) || !isRecord(b)) return 0;
  const lat1 = toRadians(a.lat);
  const lat2 = toRadians(b.lat);
  const dLat = lat2 - lat1;
  const dLon = toRadians(b.lon - a.lon);
  const h =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
  return 2 * WGS84_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

export class LocalProjection {
  constructor(origin = DEFAULT_ORIGIN) {
    if (!isRecord(origin) || !isFiniteNumber(origin.lat) || !isFiniteNumber(origin.lon)) {
      throw new TypeError('LocalProjection origin requires finite lat and lon');
    }
    this.origin = { lat: origin.lat, lon: origin.lon };
    this.lonScale = Math.cos(toRadians(origin.lat)) * DEG_TO_RAD * WGS84_RADIUS_M;
    this.latScale = DEG_TO_RAD * WGS84_RADIUS_M;
  }

  /** WGS84 lon/lat → local metres. */
  project(lon, lat, elevation = 0) {
    if (!isFiniteNumber(lon) || !isFiniteNumber(lat)) {
      throw new TypeError('project() requires finite lon/lat');
    }
    return {
      x: (lon - this.origin.lon) * this.lonScale,
      y: isFiniteNumber(elevation) ? elevation : 0,
      z: -(lat - this.origin.lat) * this.latScale,
    };
  }

  /** Local metres → WGS84. */
  unproject(x, z = 0) {
    return {
      lon: this.origin.lon + x / this.lonScale,
      lat: this.origin.lat - z / this.latScale,
    };
  }

  projectCoordinate(coordinate) {
    if (!Array.isArray(coordinate) || coordinate.length < 2) {
      throw new TypeError('Coordinate must be [lon, lat]');
    }
    return this.project(coordinate[0], coordinate[1], coordinate[2] ?? 0);
  }
}

export function localToLonLat(x, z, origin) {
  return new LocalProjection(origin).unproject(x, z);
}

export function lonLatToLocal(lon, lat, origin) {
  return new LocalProjection(origin).project(lon, lat);
}

/** Signed area in the local x/z plane. */
export function signedRingArea(ring) {
  if (!Array.isArray(ring) || ring.length < 3) return 0;
  let area = 0;
  for (let i = 0; i < ring.length; i += 1) {
    const a = ring[i];
    const b = ring[(i + 1) % ring.length];
    const ax = Array.isArray(a) ? a[0] : a.x;
    const az = Array.isArray(a) ? a[1] : a.z;
    const bx = Array.isArray(b) ? b[0] : b.x;
    const bz = Array.isArray(b) ? b[1] : b.z;
    area += ax * bz - bx * az;
  }
  return area / 2;
}

export function polygonAreaM2(rings = []) {
  if (!rings.length) return 0;
  const outer = Math.abs(signedRingArea(rings[0]));
  const holes = rings.slice(1).reduce((sum, ring) => sum + Math.abs(signedRingArea(ring)), 0);
  return Math.max(0, outer - holes);
}

export function ringCentroid(ring = []) {
  if (!Array.isArray(ring) || ring.length < 3) return { x: 0, z: 0 };
  let area = 0;
  let cx = 0;
  let cz = 0;
  for (let i = 0; i < ring.length; i += 1) {
    const a = ring[i];
    const b = ring[(i + 1) % ring.length];
    const ax = Array.isArray(a) ? a[0] : a.x;
    const az = Array.isArray(a) ? a[1] : a.z;
    const bx = Array.isArray(b) ? b[0] : b.x;
    const bz = Array.isArray(b) ? b[1] : b.z;
    const cross = ax * bz - bx * az;
    area += cross;
    cx += (ax + bx) * cross;
    cz += (az + bz) * cross;
  }
  if (Math.abs(area) < 1e-9) {
    const total = ring.reduce(
      (sum, point) => ({
        x: sum.x + (Array.isArray(point) ? point[0] : point.x),
        z: sum.z + (Array.isArray(point) ? point[1] : point.z),
      }),
      { x: 0, z: 0 },
    );
    return { x: total.x / ring.length, z: total.z / ring.length };
  }
  return { x: cx / (3 * area), z: cz / (3 * area) };
}

export function geometryBounds(rings = []) {
  const bounds = {
    minX: Number.POSITIVE_INFINITY,
    maxX: Number.NEGATIVE_INFINITY,
    minZ: Number.POSITIVE_INFINITY,
    maxZ: Number.NEGATIVE_INFINITY,
  };
  for (const ring of rings) {
    for (const point of ring) {
      const x = Array.isArray(point) ? point[0] : point.x;
      const z = Array.isArray(point) ? point[1] : point.z;
      if (!isFiniteNumber(x) || !isFiniteNumber(z)) continue;
      bounds.minX = Math.min(bounds.minX, x);
      bounds.maxX = Math.max(bounds.maxX, x);
      bounds.minZ = Math.min(bounds.minZ, z);
      bounds.maxZ = Math.max(bounds.maxZ, z);
    }
  }
  if (!Number.isFinite(bounds.minX)) {
    return { minX: -1, maxX: 1, minZ: -1, maxZ: 1, width: 2, depth: 2 };
  }
  return {
    ...bounds,
    width: bounds.maxX - bounds.minX,
    depth: bounds.maxZ - bounds.minZ,
  };
}

function cleanCoordinate(coord) {
  if (!Array.isArray(coord) || coord.length < 2) return null;
  const lon = Number(coord[0]);
  const lat = Number(coord[1]);
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) return null;
  return [lon, lat];
}

function cleanRing(ring) {
  if (!Array.isArray(ring)) return [];
  const cleaned = ring.map(cleanCoordinate).filter(Boolean);
  if (cleaned.length > 1) {
    const first = cleaned[0];
    const last = cleaned[cleaned.length - 1];
    if (first[0] === last[0] && first[1] === last[1]) cleaned.pop();
  }
  return cleaned.length >= 3 ? cleaned : [];
}

/**
 * Extract GeoJSON polygon rings as arrays of [lon, lat].
 * Supports Polygon and MultiPolygon. Invalid rings are returned in warnings.
 */
export function extractGeoJsonPolygons(footprint) {
  const polygons = [];
  const warnings = [];
  if (!isRecord(footprint)) {
    return { polygons, warnings: ['Footprint is missing or not an object.'] };
  }
  if (footprint.type === 'Polygon' && Array.isArray(footprint.coordinates)) {
    const rings = footprint.coordinates.map(cleanRing).filter((ring) => ring.length);
    if (rings.length) polygons.push(rings);
    else warnings.push('Polygon had no valid rings.');
  } else if (footprint.type === 'MultiPolygon' && Array.isArray(footprint.coordinates)) {
    footprint.coordinates.forEach((polygon, index) => {
      const rings = Array.isArray(polygon)
        ? polygon.map(cleanRing).filter((ring) => ring.length)
        : [];
      if (rings.length) polygons.push(rings);
      else warnings.push(`MultiPolygon part ${index} had no valid rings.`);
    });
  } else {
    warnings.push('Footprint must be a GeoJSON Polygon or MultiPolygon.');
  }
  return { polygons, warnings };
}

export function ringToLocal(ring, projection, coordinateSystem = 'wgs84') {
  if (coordinateSystem === 'local') {
    return ring.map(([x, z]) => ({ x: Number(x), z: Number(z) })).filter(
      (point) => isFiniteNumber(point.x) && isFiniteNumber(point.z),
    );
  }
  return ring
    .map(([lon, lat]) => {
      try {
        const point = projection.project(lon, lat);
        return { x: point.x, z: point.z };
      } catch {
        return null;
      }
    })
    .filter(Boolean);
}

/**
 * Convert a building footprint to local polygon rings.
 * Returns { polygons: [{ rings: [{x,z},...], areaM2, centroid }], warnings }.
 */
export function projectFootprint(footprint, projection, coordinateSystem = 'wgs84') {
  const { polygons: geoPolygons, warnings } = extractGeoJsonPolygons(footprint);
  const polygons = [];
  geoPolygons.forEach((polygon, polygonIndex) => {
    const rings = polygon
      .map((ring) => ringToLocal(ring, projection, coordinateSystem))
      .filter((ring) => ring.length >= 3);
    if (!rings.length) {
      warnings.push(`Footprint part ${polygonIndex} collapsed after projection.`);
      return;
    }
    polygons.push({
      rings,
      areaM2: polygonAreaM2(rings),
      centroid: ringCentroid(rings[0]),
    });
  });
  return { polygons, warnings };
}

export function collectLonLatPoints(footprint) {
  const { polygons } = extractGeoJsonPolygons(footprint);
  return polygons.flatMap((rings) => rings[0]);
}

export function deriveOrigin(buildings = [], location = {}) {
  if (isFiniteNumber(location?.lat) && isFiniteNumber(location?.lon)) {
    return { lat: location.lat, lon: location.lon };
  }
  const points = buildings.flatMap((building) => {
    if (building?.coordinate_system === 'local') return [];
    return collectLonLatPoints(building?.footprint);
  });
  if (!points.length) return { ...DEFAULT_ORIGIN };
  const sum = points.reduce((acc, [lon, lat]) => ({ lon: acc.lon + lon, lat: acc.lat + lat }), {
    lon: 0,
    lat: 0,
  });
  return { lon: sum.lon / points.length, lat: sum.lat / points.length };
}

export function deriveBounds(projectedPolygons = []) {
  const rings = projectedPolygons.flatMap((polygon) => polygon.rings);
  return geometryBounds(rings);
}

export function compassBearing(a, b) {
  if (!isRecord(a) || !isRecord(b)) return 0;
  const y = Math.sin(toRadians(b.lon - a.lon)) * Math.cos(toRadians(b.lat));
  const x =
    Math.cos(toRadians(a.lat)) * Math.sin(toRadians(b.lat)) -
    Math.sin(toRadians(a.lat)) * Math.cos(toRadians(b.lat)) * Math.cos(toRadians(b.lon - a.lon));
  return (Math.atan2(y, x) * RAD_TO_DEG + 360) % 360;
}
