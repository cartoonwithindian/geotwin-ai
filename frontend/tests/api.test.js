import { describe, expect, it } from 'vitest';
import { GeoTwinApi, ApiError } from '../src/api.js';
import { apiUrl, normaliseBase, resolveAssetUrl, websocketUrl } from '../src/lib/urls.js';

describe('URL building', () => {
  it('keeps same-origin API defaults', () => {
    expect(apiUrl('/api/v1/projects', '')).toBe('/api/v1/projects');
    expect(normaliseBase('http://localhost:8000/')).toBe('http://localhost:8000');
  });

  it('avoids duplicating /api/v1', () => {
    expect(apiUrl('/api/v1/models', 'http://localhost:8000/api/v1')).toBe(
      'http://localhost:8000/api/v1/models',
    );
    expect(apiUrl('/api/v1/models', 'http://localhost:8000')).toBe(
      'http://localhost:8000/api/v1/models',
    );
  });

  it('resolves relative model assets against the metadata document', () => {
    expect(
      resolveAssetUrl('model.glb', { documentUrl: 'http://localhost:5173/models/demo/metadata.json' }),
    ).toBe('http://localhost:5173/models/demo/model.glb');
    expect(resolveAssetUrl('https://cdn.example/model.glb')).toBe('https://cdn.example/model.glb');
  });

  it('derives websocket URLs from the configured API origin', () => {
    expect(
      websocketUrl('project one', { apiBaseUrl: 'https://api.example.com', location: { protocol: 'https:', host: 'app.example.com' } }),
    ).toBe('wss://api.example.com/ws/projects/project%20one');
    expect(
      websocketUrl('demo', { wsBaseUrl: 'ws://localhost:9000', location: { protocol: 'http:', host: 'localhost:5173' } }),
    ).toBe('ws://localhost:9000/ws/projects/demo');
  });
});

function jsonResponse(payload, { ok = true, status = 200 } = {}) {
  return {
    ok,
    status,
    async json() {
      return payload;
    },
    async text() {
      return JSON.stringify(payload);
    },
  };
}

describe('GeoTwinApi', () => {
  it('posts the documented project contract and normalises the response', async () => {
    const calls = [];
    const api = new GeoTwinApi({
      baseUrl: 'http://localhost:8000',
      apiKey: 'test-key',
      fetchImpl: async (url, init) => {
        calls.push({ url, init });
        return jsonResponse({
          project_id: 'p1',
          name: 'Example University',
          query: 'Example University, Delhi',
          location_name: 'Example University',
          latitude: 28.6,
          longitude: 77.2,
          status: 'created',
          buildings: [],
        });
      },
    });
    const project = await api.createProject({ query: 'Example University, Delhi' });
    expect(project.id).toBe('p1');
    expect(project.location.name).toBe('Example University');
    expect(project.location.lat).toBe(28.6);
    expect(calls[0].url).toBe('http://localhost:8000/api/v1/projects');
    expect(calls[0].init.method).toBe('POST');
    const body = JSON.parse(calls[0].init.body);
    expect(body).toEqual({ name: 'Example University, Delhi', query: 'Example University, Delhi' });
    expect(body.location).toBeUndefined();
    expect(calls[0].init.headers['X-API-Key']).toBe('test-key');
  });

  it('starts research and reads its status and report against Agent 1 endpoints', async () => {
    const calls = [];
    const api = new GeoTwinApi({
      baseUrl: 'http://localhost:8000',
      fetchImpl: async (url, init) => {
        calls.push({ url, method: init?.method ?? 'GET' });
        if (url.endsWith('/research/status')) return jsonResponse({ status: 'researching', progress: 25 });
        if (url.endsWith('/research') && (init?.method ?? 'GET') === 'GET') {
          return jsonResponse({ project_id: 'p1', sources: [], claims: [], confidence: 0.4 });
        }
        return jsonResponse({ project_id: 'p1', status: 'researching' });
      },
    });
    await api.startResearch('p1');
    const status = await api.getResearchStatus('p1');
    const report = await api.getResearch('p1');
    expect(calls[0]).toEqual({ url: 'http://localhost:8000/api/v1/projects/p1/research', method: 'POST' });
    expect(calls[1].url).toBe('http://localhost:8000/api/v1/projects/p1/research/status');
    expect(calls[2].url).toBe('http://localhost:8000/api/v1/projects/p1/research');
    expect(status.status).toBe('researching');
    expect(report.confidence).toBe(0.4);
  });

  it('normalises a generated model job', async () => {
    const api = new GeoTwinApi({
      fetchImpl: async () =>
        jsonResponse({
          model_id: 'm1',
          project_id: 'p1',
          status: 'running',
          progress: 0.5,
          assets: { glb: '/api/v1/assets/m1.glb' },
        }),
    });
    const job = await api.generateModel('p1', { quality: 'balanced' });
    expect(job.id).toBe('m1');
    expect(job.status).toBe('running');
    expect(job.progress).toBe(50);
    expect(job.glbUrl).toBe('/api/v1/assets/m1.glb');
  });

  it('rejects malformed project responses instead of fabricating an id', async () => {
    const api = new GeoTwinApi({ fetchImpl: async () => jsonResponse({ location: {} }) });
    await expect(api.createProject({ name: 'Delhi' })).rejects.toMatchObject({
      code: 'invalid_contract',
    });
  });

  it('surfaces HTTP detail and status', async () => {
    const api = new GeoTwinApi({
      fetchImpl: async () =>
        jsonResponse({ detail: 'Project not found', code: 'not_found' }, { ok: false, status: 404 }),
    });
    const error = await api.getProject('missing').catch((value) => value);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(404);
    expect(error.code).toBe('not_found');
    expect(error.message).toBe('Project not found');
  });

  it('reports network failures with an actionable message', async () => {
    const api = new GeoTwinApi({
      baseUrl: 'http://localhost:8000',
      fetchImpl: async () => {
        throw new TypeError('fetch failed');
      },
    });
    await expect(api.getProject('p1')).rejects.toMatchObject({ code: 'network_error' });
  });
});
