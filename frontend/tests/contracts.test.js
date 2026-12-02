import { describe, expect, it } from 'vitest';
import {
  confidenceLabel,
  confidenceTone,
  floorSourceLabel,
  getBuildings,
  normaliseBuilding,
  normaliseFloor,
  normaliseJobStatus,
  normaliseModelJob,
  normalisePercent,
  normaliseProgressEvent,
  normaliseProject,
  normaliseStage,
  normaliseStep,
  stagePercent,
} from '../src/lib/contracts.js';

const FLOOR = {
  id: 'library-l0',
  level: 0,
  name: 'Ground floor',
  elevation_m: 0,
  height_m: 4.2,
  plan_status: 'authorized',
  authorized: true,
  document_ref: 'samples/authorized_demo_plan.json',
  confidence: 0.92,
  rooms: [
    { id: 'reading', name: 'Reading Hall', type: 'library', confidence: 0.9 },
    { id: 'security-room', name: 'Security Office', type: 'security', sensitive: true },
  ],
  corridors: [{ id: 'corridor', name: 'Main corridor' }],
};

function metadataBuilding(extra = {}) {
  return {
    id: 'library',
    name: 'Central Library',
    geometry_status: 'estimated',
    confidence: 0.56,
    height_m: 17.4,
    height_estimated: true,
    floors_documented: 1,
    floors_total: 4,
    floor_height_m: 4.2,
    interior: { authorized: true, room_count: 1 },
    floors: [FLOOR],
    sources: [{ id: 'fixture', title: 'Synthetic fixture', type: 'fixture' }],
    warnings: ['Synthetic footprint.'],
    ...extra,
  };
}

describe('building and floor normalisation', () => {
  it('recognises metadata-level interior authorization with a floor document reference', () => {
    const building = normaliseBuilding(metadataBuilding());
    expect(building.interiorAuthorized).toBe(true);
    expect(building.interiorAuthorization.document_ref).toBe('samples/authorized_demo_plan.json');
    expect(building.floors[0].authorized).toBe(true);
    expect(building.floors[0].documentRef).toBe('samples/authorized_demo_plan.json');
    expect(building.floors[0].planStatus).toBe('authorized');
  });

  it('does not grant interior access from a bare authorized flag', () => {
    const building = normaliseBuilding(metadataBuilding({
      interior: { authorized: true },
      floors: [{ ...FLOOR, document_ref: null }],
    }));
    expect(building.interiorAuthorized).toBe(false);
    expect(building.interiorAuthorization).toBeNull();
  });

  it('keeps sensitive rooms flagged rather than silently exposing them', () => {
    const floor = normaliseFloor(FLOOR);
    expect(floor.rooms).toHaveLength(2);
    expect(floor.rooms[1].sensitive).toBe(true);
  });

  it('reads alternate field names without inventing missing values', () => {
    const building = normaliseBuilding({
      id: 'annex',
      name: 'Annex',
      floor_height: 3.4,
      number_of_floors: 2,
      footprint: null,
    });
    expect(building.floorHeight).toBe(3.4);
    expect(building.floorsTotal).toBe(2);
    expect(building.height).toBeNull();
    expect(building.interiorAuthorized).toBe(false);
  });

  it('reads Agent 1 building contract fields without inventing values', () => {
    const building = normaliseBuilding({
      building_id: 'b1',
      name: null,
      footprint: { type: 'Polygon', coordinates: [[[77.2, 28.6], [77.21, 28.6], [77.21, 28.61], [77.2, 28.6]]] },
      floors: 4,
      height_meters: 12.8,
      floor_information: { status: 'estimated', verified: false },
      height_information: { status: 'estimated', verified: false },
      interior: [
        {
          document_id: 'd1',
          filename: 'plan.pdf',
          placement: 'unplaced',
          rooms: [{ label: 'Reading Hall' }],
          corridors: [],
        },
      ],
    });
    expect(building.id).toBe('b1');
    expect(building.height).toBe(12.8);
    expect(building.heightEstimated).toBe(true);
    expect(building.floorsTotal).toBe(4);
    expect(building.floorsDocumented).toBeNull();
    expect(building.interiorAuthorized).toBe(false);
    expect(building.interiorDocuments).toHaveLength(1);
    expect(building.interiorDocuments[0].roomCount).toBe(1);
  });

  it('finds buildings across supported payload shapes', () => {
    expect(getBuildings({ buildings: [metadataBuilding()] })).toHaveLength(1);
    expect(getBuildings({ project: { buildings: [metadataBuilding()] } })).toHaveLength(1);
    expect(getBuildings({ data: { buildings: [metadataBuilding()] } })).toHaveLength(1);
    expect(getBuildings({})).toEqual([]);
  });
});

describe('progress and job normalisation', () => {
  it('accepts 0..1 and 0..100 progress scales', () => {
    expect(normalisePercent(0.42)).toBe(42);
    expect(normalisePercent(42)).toBe(42);
    expect(normalisePercent(125)).toBe(100);
    expect(normalisePercent('invalid', 7)).toBe(7);
  });

  it('normalises stage aliases and canonical percentages', () => {
    expect(normaliseStage('geometry_complete')).toBe('geometry_generating');
    expect(normaliseStage('Location Resolved')).toBe('location_identified');
    expect(stagePercent('model_exported')).toBe(88);
    expect(normaliseStep('ready').id).toBe('model_ready');
  });

  it('normalises model-job URL and status aliases', () => {
    const job = normaliseModelJob({
      model_id: 'm1',
      project_id: 'p1',
      status: 'complete',
      progress_percent: 100,
      glb_url: 'https://cdn.example/model.glb',
      files: { gltf: 'model.gltf', metadata: 'metadata.json', geometry: 'geometry.json' },
    });
    expect(job.id).toBe('m1');
    expect(job.status).toBe('ready');
    expect(job.progress).toBe(100);
    expect(job.glbUrl).toBe('https://cdn.example/model.glb');
    expect(job.gltfUrl).toBe('model.gltf');
    expect(job.metadataUrl).toBe('metadata.json');
    expect(job.geometryUrl).toBe('geometry.json');
  });

  it('reads Agent 1 nested model URLs and geometry spec URL', () => {
    const job = normaliseModelJob({
      model_id: 'm1',
      project_id: 'p1',
      status: 'completed',
      progress: 100,
      geometry_spec_url: 'http://localhost:8000/files/model_jobs/m1/geometry.json',
      model: {
        format: 'glb',
        url: 'http://localhost:8000/files/models/p1/m1/model.glb',
        validated: true,
      },
    });
    expect(job.status).toBe('ready');
    expect(job.glbUrl).toBe('http://localhost:8000/files/models/p1/m1/model.glb');
    expect(job.geometryUrl).toBe('http://localhost:8000/files/model_jobs/m1/geometry.json');
    expect(job.validated).toBe(true);
  });

  it('maps Agent 1 progress event types to viewer stages', () => {
    expect(normaliseProgressEvent({ type: 'model_queued', stage: 'model', progress: 2 }).stage).toBe('queued');
    expect(normaliseProgressEvent({ type: 'buildings_identified', stage: 'geospatial', progress: 25 }).stage).toBe('buildings_identified');
    expect(normaliseProgressEvent({ type: 'model_completed', stage: 'model', progress: 100 }).stage).toBe('model_ready');
    expect(normaliseProgressEvent({ type: 'model_failed', stage: 'failed', progress: 0 }).status).toBe('failed');
  });

  it('normalises nested websocket progress events', () => {
    const event = normaliseProgressEvent({
      type: 'progress',
      project_id: 'p1',
      data: { stage: 'model_ready', percent: 0.9, message: 'Almost done' },
    });
    expect(event.projectId).toBe('p1');
    expect(event.stage).toBe('model_ready');
    expect(event.status).toBe('complete');
    expect(event.percent).toBe(90);
    expect(event.message).toBe('Almost done');
  });

  it('uses terminal event types and defaults', () => {
    expect(normaliseProgressEvent({ type: 'completed' }).stage).toBe('model_ready');
    expect(normaliseProgressEvent({ type: 'failed' }).status).toBe('failed');
    expect(normaliseProgressEvent('not-an-object')).toBeNull();
    expect(normaliseProgressEvent({ type: 'heartbeat' })).not.toBeNull();
  });

  it('normalises status synonyms', () => {
    expect(normaliseJobStatus('in_progress')).toBe('running');
    expect(normaliseJobStatus('succeeded')).toBe('ready');
    expect(normaliseJobStatus('partial_success')).toBe('partial');
    expect(normaliseJobStatus('unknown')).toBe('unknown');
  });
});

describe('project and display helpers', () => {
  it('normalises project sources and deduplicates them', () => {
    const project = normaliseProject({
      project_id: 'p1',
      location: { name: 'Delhi', lat: 28.6, lon: 77.2 },
      sources: [
        { id: 'a', title: 'Source A', url: 'https://a.example' },
        { id: 'a', title: 'Duplicate' },
      ],
    });
    expect(project.id).toBe('p1');
    expect(project.location.name).toBe('Delhi');
    expect(project.sources).toHaveLength(1);
  });

  it('maps confidence and floor status labels for the UI', () => {
    expect(confidenceLabel(0.9)).toBe('High');
    expect(confidenceTone(0.9)).toBe('good');
    expect(confidenceLabel(null)).toBe('Unscored');
    expect(floorSourceLabel('authorized')).toBe('AUTHORIZED');
    expect(floorSourceLabel('unknown')).toBe('UNKNOWN');
  });
});
