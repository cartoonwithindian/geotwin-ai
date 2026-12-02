import { describe, expect, it } from 'vitest';
import { localFootprintFromEnu, metadataFromGeometrySpec } from '../src/lib/spec.js';

const SPEC = {
  schema_version: '1.0.0',
  model_id: 'm1',
  project_id: 'p1',
  crs: { origin: { latitude: 28.6, longitude: 77.2 } },
  buildings: [
    {
      building_id: 'b1',
      name: 'Main Hall',
      footprint_enu: [[[-10, -10], [10, -10], [10, 10], [-10, 10], [-10, -10]]],
      height_meters: 12,
      height_status: 'verified',
      floors: 3,
      floor_status: 'verified',
    },
    {
      building_id: 'b2',
      name: 'Unknown Height',
      footprint_enu: [[[40, -5], [50, -5], [50, 5], [40, 5], [40, -5]]],
      height_meters: null,
      estimated_height_meters: null,
      floors: null,
      floor_status: 'unknown',
    },
  ],
  warnings: ['Nothing was fabricated.'],
};

describe('geometry-spec viewer metadata', () => {
  it('converts ENU east/north into local x/z without a second projection', () => {
    const footprint = localFootprintFromEnu([[[0, 0], [10, 0], [10, 10], [0, 0]]]);
    expect(footprint.type).toBe('Polygon');
    expect(footprint.coordinates[0][1]).toEqual([10, 0]);
    expect(footprint.coordinates[0][2]).toEqual([10, -10]);
  });

  it('keeps unknown heights and null floor counts as unknown', () => {
    const metadata = metadataFromGeometrySpec(SPEC);
    const [known, unknown] = metadata.buildings;
    expect(known.height_m).toBe(12);
    expect(known.floors_total).toBe(3);
    expect(known.floors_documented).toBe(3);
    expect(known.centroid).toEqual([0, 0, 0]);
    expect(unknown.height_m).toBeNull();
    expect(unknown.floors_total).toBeNull();
    expect(unknown.centroid).toEqual([45, 0, 0]);
    expect(unknown.has_geometry).toBe(true);
  });

  it('carries the documented origin and warnings', () => {
    const metadata = metadataFromGeometrySpec(SPEC);
    expect(metadata.coordinate_system.origin).toEqual({ lat: 28.6, lon: 77.2 });
    expect(metadata.warnings).toEqual(['Nothing was fabricated.']);
    expect(metadataFromGeometrySpec(null)).toBeNull();
  });
});
