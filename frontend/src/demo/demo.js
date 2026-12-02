import { normaliseModelJob, normaliseProject } from '../lib/contracts.js';

export function resolveDocumentFile(baseDocumentUrl, file) {
  if (!file) return '';
  try {
    const base = new URL(baseDocumentUrl, globalThis.location?.href ?? 'http://localhost/');
    return new URL(file, base).href;
  } catch {
    return String(file);
  }
}

export function projectFromMetadata(metadata, metadataUrl = '/models/demo/metadata.json') {
  const projectId = metadata?.project_id ?? metadata?.model_id ?? 'demo-example-university';
  const raw = {
    project_id: projectId,
    location: metadata?.location ?? {
      name: metadata?.dataset?.name ?? 'Example University, Delhi',
      display_name: metadata?.dataset?.name ?? 'Example University',
      lat: metadata?.coordinate_system?.origin?.lat ?? null,
      lon: metadata?.coordinate_system?.origin?.lon ?? null,
    },
    confidence: metadata?.confidence ?? metadata?.dataset?.confidence ?? 0.42,
    sources: metadata?.sources ?? [],
    buildings: metadata?.buildings ?? [],
    warnings: metadata?.warnings ?? [],
    dataset: metadata?.dataset ?? {
      name: 'Synthetic demonstration campus',
      is_sample: true,
      note: 'Generated sample. Not a survey of a real institution.',
    },
    origin: metadata?.coordinate_system?.origin ?? metadata?.origin ?? null,
    terrain: metadata?.terrain ?? metadata?.environment?.terrain ?? null,
    paths: metadata?.paths ?? metadata?.environment?.paths ?? [],
    model_job: {
      model_id: metadata?.model_id ?? `${projectId}-model`,
      project_id: projectId,
      status: 'ready',
      progress: 100,
      glb_url: resolveDocumentFile(metadataUrl, metadata?.files?.glb ?? 'model.glb'),
      gltf_url: metadata?.files?.gltf ? resolveDocumentFile(metadataUrl, metadata.files.gltf) : null,
      metadata_url: metadata?.files?.metadata
        ? resolveDocumentFile(metadataUrl, metadata.files.metadata)
        : metadataUrl,
      geometry_url: metadata?.files?.geometry
        ? resolveDocumentFile(metadataUrl, metadata.files.geometry)
        : resolveDocumentFile(metadataUrl, 'geometry.json'),
      building_count: metadata?.buildings?.length ?? null,
      warnings: metadata?.warnings ?? [],
    },
  };
  return normaliseProject(raw);
}

export function demoJobFromMetadata(metadata, metadataUrl) {
  const project = projectFromMetadata(metadata, metadataUrl);
  return normaliseModelJob(project.modelJob);
}

export function demoEnvironmentFromMetadata(metadata, geometry = null) {
  return {
    origin: metadata?.coordinate_system?.origin ?? metadata?.origin ?? null,
    terrain: geometry?.terrain ?? metadata?.terrain ?? metadata?.environment?.terrain ?? null,
    paths: geometry?.paths ?? metadata?.paths ?? metadata?.environment?.paths ?? [],
    bounds: geometry?.bounds ?? metadata?.bounds ?? null,
    skipTerrain: (metadata?.included_layers ?? []).includes('terrain'),
    skipPaths: (metadata?.included_layers ?? []).includes('paths'),
  };
}
