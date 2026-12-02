import { describe, expect, it } from 'vitest';
import { buildFallbackCampus } from '../src/viewer/fallback_geometry.js';

const ORIGIN = { lat: 28.545, lon: 77.192 };
const SQUARE = {
  type: 'Polygon',
  coordinates: [[
    [77.192, 28.545],
    [77.1922, 28.545],
    [77.1922, 28.5451],
    [77.192, 28.5451],
    [77.192, 28.545],
  ]],
};

function room() {
  return {
    id: 'room-1',
    name: 'Reading Hall',
    type: 'library',
    polygon: {
      type: 'Polygon',
      coordinates: [[
        [77.19204, 28.54502],
        [77.19208, 28.54502],
        [77.19208, 28.54506],
        [77.19204, 28.54506],
        [77.19204, 28.54502],
      ]],
    },
  };
}

function building(extra = {}) {
  return {
    id: 'library',
    name: 'Central Library',
    geometry_status: 'estimated',
    footprint: SQUARE,
    height_m: 12,
    floors_documented: 1,
    floors_total: 2,
    floors: [{
      level: 0,
      name: 'Ground floor',
      plan_status: 'authorized',
      authorized: true,
      document_ref: 'plan.json',
      rooms: [room()],
      corridors: [],
    }],
    ...extra,
  };
}

describe('client-side fallback geometry', () => {
  it('builds real meshes from WGS84 footprints without a GLB', () => {
    const campus = buildFallbackCampus({ origin: ORIGIN, buildings: [building()] });
    expect(campus.userData.buildingCount).toBe(1);
    expect(campus.userData.campusBounds.width).toBeGreaterThan(10);
    let meshCount = 0;
    campus.traverse((object) => {
      if (object.isMesh) meshCount += 1;
    });
    expect(meshCount).toBeGreaterThan(2);
  });

  it('does not generate interior rooms without explicit authorization', () => {
    const campus = buildFallbackCampus({
      origin: ORIGIN,
      buildings: [building({ interior: { authorized: false }, floors: [{ ...building().floors[0], document_ref: undefined }] })],
    });
    const interiors = campus.getObjectByName('Interiors_library');
    expect(interiors?.children.length ?? 0).toBe(0);
    expect(campus.userData.warnings.join(' ')).toMatch(/no authorization|not generated/i);
  });

  it('keeps missing footprints as warnings and continues other buildings', () => {
    const campus = buildFallbackCampus({
      origin: ORIGIN,
      buildings: [
        building({ id: 'annex', name: 'Annex', footprint: null }),
        building({ id: 'library', name: 'Library' }),
      ],
    });
    expect(campus.userData.buildingCount).toBe(1);
    expect(campus.userData.warnings.join(' ')).toMatch(/Annex: no valid footprint/);
  });
});
