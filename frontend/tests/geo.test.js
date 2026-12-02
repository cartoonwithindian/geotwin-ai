import { describe, expect, it } from 'vitest';
import {
  compassBearing,
  deriveOrigin,
  extractGeoJsonPolygons,
  haversineMeters,
  LocalProjection,
  lonLatToLocal,
  polygonAreaM2,
  projectFootprint,
  ringCentroid,
  signedRingArea,
} from '../src/lib/geo.js';

const ORIGIN = { lat: 28.545, lon: 77.192 };

describe('local ENU projection', () => {
  it('converts degrees to metres rather than treating them as metres', () => {
    const projection = new LocalProjection(ORIGIN);
    const east = projection.project(ORIGIN.lon + 0.001, ORIGIN.lat);
    const south = projection.project(ORIGIN.lon, ORIGIN.lat - 0.001);
    expect(east.x).toBeGreaterThan(95);
    expect(east.x).toBeLessThan(100);
    expect(east.z).toBeCloseTo(0, 6);
    expect(south.z).toBeGreaterThan(110);
    expect(south.z).toBeLessThan(113);
    expect(south.x).toBeCloseTo(0, 6);
  });

  it('round-trips a lon/lat through local coordinates', () => {
    const projection = new LocalProjection(ORIGIN);
    const point = projection.project(77.193, 28.546, 12);
    const back = projection.unproject(point.x, point.z);
    expect(back.lon).toBeCloseTo(77.193, 10);
    expect(back.lat).toBeCloseTo(28.546, 10);
    expect(point.y).toBe(12);
  });

  it('matches the shared haversine helper at short distances', () => {
    const projected = lonLatToLocal(ORIGIN.lon, ORIGIN.lat + 0.001, ORIGIN);
    const distance = haversineMeters(ORIGIN, { lat: ORIGIN.lat + 0.001, lon: ORIGIN.lon });
    expect(Math.abs(projected.z)).toBeCloseTo(distance, 0);
  });
});

describe('polygon helpers', () => {
  it('computes a true area centroid', () => {
    const centroid = ringCentroid([
      [0, 0],
      [10, 0],
      [10, 4],
      [0, 4],
    ]);
    expect(centroid.x).toBeCloseTo(5, 8);
    expect(centroid.z).toBeCloseTo(2, 8);
  });

  it('subtracts courtyard holes from footprint area', () => {
    const outer = [
      [0, 0],
      [20, 0],
      [20, 20],
      [0, 20],
    ];
    const hole = [
      [5, 5],
      [15, 5],
      [15, 15],
      [5, 15],
    ];
    expect(signedRingArea(outer)).toBeGreaterThan(0);
    expect(polygonAreaM2([outer, hole])).toBeCloseTo(300, 5);
  });

  it('projects WGS84 footprints and preserves holes', () => {
    const projection = new LocalProjection(ORIGIN);
    const footprint = {
      type: 'Polygon',
      coordinates: [
        [
          [ORIGIN.lon, ORIGIN.lat],
          [ORIGIN.lon + 0.0002, ORIGIN.lat],
          [ORIGIN.lon + 0.0002, ORIGIN.lat + 0.0001],
          [ORIGIN.lon, ORIGIN.lat + 0.0001],
          [ORIGIN.lon, ORIGIN.lat],
        ],
        [
          [ORIGIN.lon + 0.00005, ORIGIN.lat + 0.000025],
          [ORIGIN.lon + 0.0001, ORIGIN.lat + 0.000025],
          [ORIGIN.lon + 0.0001, ORIGIN.lat + 0.00005],
          [ORIGIN.lon + 0.00005, ORIGIN.lat + 0.00005],
          [ORIGIN.lon + 0.00005, ORIGIN.lat + 0.000025],
        ],
      ],
    };
    const { polygons, warnings } = projectFootprint(footprint, projection);
    expect(warnings).toEqual([]);
    expect(polygons).toHaveLength(1);
    expect(polygons[0].rings).toHaveLength(2);
    expect(polygons[0].areaM2).toBeGreaterThan(150);
    expect(polygons[0].areaM2).toBeLessThan(250);
  });

  it('reports invalid footprints instead of inventing a polygon', () => {
    const extracted = extractGeoJsonPolygons({ type: 'Point', coordinates: [0, 0] });
    expect(extracted.polygons).toEqual([]);
    expect(extracted.warnings.join(' ')).toMatch(/GeoJSON Polygon/);
  });
});

describe('origin and bearing', () => {
  it('prefers an explicit location and otherwise averages footprint vertices', () => {
    const explicit = deriveOrigin([], { lat: 1, lon: 2 });
    expect(explicit).toEqual({ lat: 1, lon: 2 });
    const buildings = [
      { footprint: { type: 'Polygon', coordinates: [[[10, 20], [12, 20], [12, 22], [10, 20]]] } },
    ];
    const derived = deriveOrigin(buildings, {});
    // The closing vertex is removed, so the three unique vertices average here.
    expect(derived.lon).toBeCloseTo(34 / 3, 6);
    expect(derived.lat).toBeCloseTo(62 / 3, 6);
  });

  it('returns a north-east bearing', () => {
    const bearing = compassBearing(ORIGIN, { lat: ORIGIN.lat + 0.001, lon: ORIGIN.lon + 0.001 });
    expect(bearing).toBeGreaterThan(40);
    expect(bearing).toBeLessThan(50);
  });
});
