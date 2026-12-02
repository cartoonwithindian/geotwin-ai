export function getRuntimeConfig() {
  const runtime =
    typeof window !== 'undefined' && window.__GEOTWIN_CONFIG__ ? window.__GEOTWIN_CONFIG__ : {};
  const env = import.meta.env ?? {};
  return {
    apiBaseUrl: normaliseBase(runtime.apiBaseUrl ?? env.VITE_API_BASE_URL ?? ''),
    wsBaseUrl: normaliseBase(runtime.wsBaseUrl ?? env.VITE_WS_BASE_URL ?? ''),
    appName: runtime.appName ?? 'GeoTwin AI',
    apiKey: runtime.apiKey ?? env.VITE_API_KEY ?? '',
    demoModelUrl: runtime.demoModelUrl ?? '/models/demo/metadata.json',
    demoMetadataUrl: runtime.demoMetadataUrl ?? '/models/demo/metadata.json',
    demoGeometryUrl: runtime.demoGeometryUrl ?? '/models/demo/geometry.json',
    demoGlbUrl: runtime.demoGlbUrl ?? '/models/demo/model.glb',
    pollIntervalMs: Number(runtime.pollIntervalMs ?? env.VITE_POLL_INTERVAL_MS ?? 2500),
  };
}

export function normaliseBase(value) {
  return String(value ?? '').trim().replace(/\/+$/, '');
}

export function stripApiVersion(path) {
  return String(path).replace(/^\/api\/v1/, '');
}

/** Build an API URL while avoiding `/api/v1/api/v1`. */
export function apiUrl(path, baseUrl = getRuntimeConfig().apiBaseUrl) {
  const pathValue = String(path ?? '');
  if (/^https?:\/\//i.test(pathValue) || pathValue.startsWith('blob:') || pathValue.startsWith('data:')) {
    return pathValue;
  }
  const base = normaliseBase(baseUrl);
  const normalPath = pathValue.startsWith('/') ? pathValue : `/${pathValue}`;
  if (!base) return normalPath;
  if (base.endsWith('/api/v1') && normalPath.startsWith('/api/v1/')) {
    return `${base}${normalPath.slice('/api/v1'.length)}`;
  }
  return `${base}${normalPath}`;
}

export function originFromUrl(url) {
  try {
    return new URL(url, globalThis.location?.href ?? 'http://localhost').origin;
  } catch {
    return '';
  }
}

/**
 * Resolve a model asset URL.
 * - absolute URLs pass through
 * - `/path` maps to the configured API origin (or same origin when proxied)
 * - `relative.glb` resolves against the metadata document, then API base
 */
export function resolveAssetUrl(value, { baseUrl = getRuntimeConfig().apiBaseUrl, documentUrl = '' } = {}) {
  const url = String(value ?? '').trim();
  if (!url) return '';
  if (/^(https?:|blob:|data:)/i.test(url)) return url;

  const base = normaliseBase(baseUrl);
  const baseOrigin = base ? originFromUrl(base) : '';
  if (url.startsWith('/')) {
    if (baseOrigin) return `${baseOrigin}${url}`;
    return url;
  }

  if (documentUrl) {
    try {
      return new URL(url, new URL(documentUrl, globalThis.location?.href ?? 'http://localhost')).href;
    } catch {
      // fall through
    }
  }
  return apiUrl(url, base || documentUrl);
}

export function websocketUrl(projectId, {
  apiBaseUrl = getRuntimeConfig().apiBaseUrl,
  wsBaseUrl = getRuntimeConfig().wsBaseUrl,
  location = globalThis.location,
} = {}) {
  const id = encodeURIComponent(String(projectId ?? '').trim());
  const path = `/ws/projects/${id}`;
  const explicit = normaliseBase(wsBaseUrl);
  if (explicit) {
    if (/^wss?:\/\//i.test(explicit)) return `${explicit}${path}`;
    if (/^https?:\/\//i.test(explicit)) return `${explicit.replace(/^http/i, 'ws')}${path}`;
    return `${location?.protocol === 'https:' ? 'wss' : 'ws'}://${explicit}${path}`;
  }
  const base = normaliseBase(apiBaseUrl);
  if (base && /^https?:\/\//i.test(base)) {
    const url = new URL(base);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${url.origin}${path}`;
  }
  const protocol = location?.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${location?.host ?? 'localhost:5173'}${path}`;
}
