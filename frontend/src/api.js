import { apiUrl, resolveAssetUrl } from './lib/urls.js';
import { normaliseModelJob, normaliseProject } from './lib/contracts.js';

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'api_error', detail = null, url = '' } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.url = url;
  }
}

export class GeoTwinApi {
  constructor({
    baseUrl,
    apiKey = '',
    fetchImpl = globalThis.fetch?.bind(globalThis),
    timeoutMs = 45000,
    onRawProject,
    onRawJob,
  } = {}) {
    this.baseUrl = baseUrl ?? undefined;
    this.apiKey = apiKey;
    this.fetchImpl = fetchImpl;
    this.timeoutMs = timeoutMs;
    this.onRawProject = onRawProject;
    this.onRawJob = onRawJob;
  }

  async createProject(input, { signal } = {}) {
    const request = typeof input === 'string' ? { query: input } : input ?? {};
    const query = String(request.query ?? request.name ?? '').trim();
    const name = String(request.name ?? query).trim();
    const body = { name, query };
    if (Number.isFinite(request.latitude) && Number.isFinite(request.longitude)) {
      body.latitude = request.latitude;
      body.longitude = request.longitude;
    }
    const raw = await this.#request('/api/v1/projects', {
      method: 'POST',
      body,
      signal,
    });
    this.onRawProject?.(raw);
    const project = normaliseProject(raw);
    if (!project.id) {
      throw new ApiError('The backend did not return a project id.', {
        code: 'invalid_contract',
        detail: raw,
      });
    }
    return project;
  }

  async startResearch(projectId, { signal } = {}) {
    return this.#request(`/api/v1/projects/${encodeURIComponent(projectId)}/research`, {
      method: 'POST',
      signal,
    });
  }

  async getResearchStatus(projectId, { signal } = {}) {
    return this.#request(
      `/api/v1/projects/${encodeURIComponent(projectId)}/research/status`,
      { signal },
    );
  }

  async getResearch(projectId, { signal } = {}) {
    return this.#request(`/api/v1/projects/${encodeURIComponent(projectId)}/research`, {
      signal,
    });
  }

  async getBuildings(projectId, { signal } = {}) {
    return this.#request(`/api/v1/projects/${encodeURIComponent(projectId)}/buildings`, {
      signal,
    });
  }

  async getProject(projectId, { signal } = {}) {
    const raw = await this.#request(`/api/v1/projects/${encodeURIComponent(projectId)}`, { signal });
    this.onRawProject?.(raw);
    return normaliseProject(raw);
  }

  async generateModel(projectId, options = {}, { signal } = {}) {
    const raw = await this.#request('/api/v1/models/generate', {
      method: 'POST',
      body: {
        project_id: projectId,
        options,
      },
      signal,
    });
    this.onRawJob?.(raw);
    const job = normaliseModelJob(raw);
    if (!job.id) {
      throw new ApiError('The backend did not return a model id.', {
        code: 'invalid_contract',
        detail: raw,
      });
    }
    return job;
  }

  async getModel(modelId, { signal } = {}) {
    const raw = await this.#request(`/api/v1/models/${encodeURIComponent(modelId)}`, { signal });
    this.onRawJob?.(raw);
    return normaliseModelJob(raw);
  }

  resolveUrl(path, { documentUrl = '' } = {}) {
    return resolveAssetUrl(path, { baseUrl: this.baseUrl, documentUrl });
  }

  async #request(path, { method = 'GET', body, signal } = {}) {
    if (typeof this.fetchImpl !== 'function') {
      throw new ApiError('This browser does not provide fetch().', { code: 'unsupported' });
    }
    const url = apiUrl(path, this.baseUrl);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), this.timeoutMs);
    const abortHandler = () => controller.abort();
    signal?.addEventListener?.('abort', abortHandler, { once: true });

    let response;
    try {
      response = await this.fetchImpl(url, {
        method,
        headers: {
          Accept: 'application/json',
          ...(body ? { 'Content-Type': 'application/json' } : {}),
          ...(this.apiKey ? { 'X-API-Key': this.apiKey } : {}),
        },
        body: body ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      });
    } catch (error) {
      if (error?.name === 'AbortError') {
        throw new ApiError('The backend request timed out.', {
          status: 0,
          code: 'timeout',
          url,
        });
      }
      throw new ApiError(
        `Cannot reach the GeoTwin backend at ${this.baseUrl || 'this origin'}. Start the API on port 8000 or configure VITE_API_BASE_URL.`,
        { code: 'network_error', detail: error?.message, url },
      );
    } finally {
      clearTimeout(timeout);
      signal?.removeEventListener?.('abort', abortHandler);
    }

    if (!response.ok) {
      let payload = null;
      try {
        payload = await response.json();
      } catch {
        try {
          payload = await response.text();
        } catch {
          payload = null;
        }
      }
      const detail =
        payload && typeof payload === 'object'
          ? payload.detail ?? payload.message ?? payload.error
          : payload;
      throw new ApiError(
        typeof detail === 'string' && detail
          ? detail
          : `Backend returned HTTP ${response.status}.`,
        {
          status: response.status,
          code: payload?.code ?? 'http_error',
          detail: payload,
          url,
        },
      );
    }

    if (response.status === 204) return {};
    try {
      return await response.json();
    } catch (error) {
      throw new ApiError('Backend returned invalid JSON.', {
        status: response.status,
        code: 'invalid_json',
        detail: error?.message,
        url,
      });
    }
  }
}
