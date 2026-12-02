# Deployment guide

This guide covers the Agent 2 frontend and geometry artifacts. Agent 1 owns the
FastAPI service, database and asset storage; the examples below assume its API
is reachable at `http://127.0.0.1:8000` behind the same reverse proxy.

## 1. Build the static frontend

```bash
cd frontend
npm ci
npm run build
```

The deployable output is `frontend/dist/`. It contains the app bundle, CSS,
`config.js` and `models/demo/` (the synthetic demo GLB, glTF, metadata and
geometry).

For a local production-like preview:

```bash
npm run preview -- --host 127.0.0.1 --port 4173
```

## 2. Configure URLs

### Preferred: runtime config

`frontend/public/config.js` is copied to `dist/config.js` and read at page load.
Replace it on the server after a build without rebuilding the bundle:

```js
window.__GEOTWIN_CONFIG__ = Object.assign(
  {
    apiBaseUrl: 'https://api.example.com',
    wsBaseUrl: '',
    apiKey: '',
    appName: 'GeoTwin AI',
    demoModelUrl: '/models/demo/metadata.json',
  },
  window.__GEOTWIN_CONFIG__ || {},
);
```

If `wsBaseUrl` is empty, the client derives `ws://`/`wss://` from `apiBaseUrl`.
If `apiBaseUrl` is empty, requests are same-origin (recommended when the API is
proxied under `/api`).

### Build-time alternative

```bash
VITE_API_BASE_URL=https://api.example.com \
VITE_WS_BASE_URL= \
npm run build
```

Never put tokens, database passwords or private signed URLs in `config.js` or
committed `.env` files.

### Same-origin recommendation

Serve the frontend and proxy `/api` and `/ws` to FastAPI on the same hostname.
This avoids CORS and mixed-content issues. If the API is on another origin:

- Add the frontend origin to FastAPI's CORS allowlist.
- Allow credentials only if actually required.
- Allow WebSocket upgrades (`/ws/`) through the proxy/CDN.
- Use HTTPS everywhere; browsers block mixed `ws://` on HTTPS pages.

## 3. Nginx example

```nginx
server {
    listen 443 ssl http2;
    server_name app.example.com;

    root /srv/geotwin/frontend/dist;
    index index.html;

    # SPA history fallback.
    location / {
        try_files $uri $uri/ /index.html;
    }

    # Runtime config should not be cached for long; replace it per environment.
    location = /config.js {
        add_header Cache-Control "no-cache";
        try_files $uri =404;
    }

    # Hashed Vite assets may be cached aggressively.
    location /assets/ {
        add_header Cache-Control "public, max-age=31536000, immutable";
        try_files $uri =404;
    }

    # Large binary assets: range requests are useful for inspection/download.
    location /models/ {
        try_files $uri =404;
        add_header Cache-Control "public, max-age=3600";
    }

    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }

    location /ws/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }
}
```

Ensure the server sends correct MIME types for model downloads. If your Nginx
installation does not already map them:

```nginx
types {
    model/gltf-binary glb;
    model/gltf+json gltf;
    application/json json;
}
```

Browser behaviour is best when `.glb` is `model/gltf-binary`, `.gltf` is
`model/gltf+json`, and `metadata.json`/`geometry.json` are
`application/json`.

## 4. Run the FastAPI backend

Example only; adapt to Agent 1's actual module and process manager:

```bash
uvicorn app.main:app \
  --host 127.0.0.1 \
  --port 8000 \
  --proxy-headers \
  --forwarded-allow-ips='127.0.0.1'
```

- Keep the API bound to loopback behind the reverse proxy.
- Terminate TLS at the proxy/Cloudflare.
- Set `CORS_ORIGINS` to the deployed frontend origin(s), not `*`, if cookies or
  authorization headers are used.
- Configure WebSocket URL validation/origin checks in FastAPI.
- Store secrets in a process manager's environment or secret store, never in
  this repository.

## 5. Cloudflare Tunnel example

This is suitable for a demo or a controlled staging deployment. Install
`cloudflared`, authenticate once, and create one named tunnel with two public
hostnames.

```bash
cloudflared tunnel login
cloudflared tunnel create geotwin-demo
```

`~/.cloudflared/config.yml`:

```yaml
tunnel: <tunnel-uuid>
credentials-file: /home/<user>/.cloudflared/<tunnel-uuid>.json

ingress:
  - hostname: app.example.com
    service: http://127.0.0.1:4173
  - hostname: api.example.com
    service: http://127.0.0.1:8000
  - service: http_status:404
```

Create DNS routes and run:

```bash
cloudflared tunnel route dns geotwin-demo app.example.com
cloudflared tunnel route dns geotwin-demo api.example.com
cloudflared tunnel run geotwin-demo
```

Then set `dist/config.js` to use `https://api.example.com` as `apiBaseUrl`, and
open `https://app.example.com/?demo=1`.

Cloudflare terminates TLS and forwards WebSocket upgrade requests. Do not expose
the FastAPI port publicly; keep it bound to `127.0.0.1`. If using Cloudflare
Access, protect the staging site and API with an access policy.

For production rather than a tunnel, use your normal container or static-host
pipeline and a managed TLS reverse proxy.

## 6. Generate production model assets

The verified exporter is the pure-Python core path:

```bash
python3 -m blender.generate \
  --input /secure/path/campus_research.json \
  --output /srv/geotwin/models/<model-id> \
  --project-id <project-id> \
  --model-id <model-id> \
  --engine core
```

Do not point `--output` at a source directory that contains unrelated files;
the exporter writes its four artifacts there. Validate the generated artifacts
before publishing:

```bash
python3 -m unittest discover -s tests/python -v
```

`export_scene` already fails on invalid GLB/glTF structure, missing required
metadata, or an authorized floor without a document reference. Keep the
generated `metadata.json` with the model; it is the provenance record, not
optional documentation.

The optional `--engine blender` path requires Blender with `bpy`. It was not
available in this environment and has not been exercised end-to-end. Use the
core path for releases until Blender export is separately validated.

## 7. Static hosting notes

The app works on any static host that supports SPA fallback:

- **Cloudflare Pages / Netlify / Vercel**: publish `frontend/dist`; rewrite
  unknown routes to `/index.html`. Ensure `/api` and `/ws` are not swallowed by
  the SPA fallback if you rely on same-origin proxying.
- **GitHub Pages**: works for the demo if the app is served at a subpath; Vite's
  `base` must be configured accordingly, and `/api` proxying is not available.
  A separate API origin is then required.
- **S3 + CloudFront**: set the error document to `index.html`, keep
  `config.js` out of long-lived caches, and upload `.glb` with the correct
  content type.

## 8. Security and operations checklist

- [ ] TLS on the frontend and API; no mixed content.
- [ ] CORS restricted to known frontend origins.
- [ ] WebSocket origin checked; no unauthenticated access to private projects.
- [ ] Access control enforced server-side for project/model IDs; the UI is not a
      security boundary.
- [ ] Interior authorization records retained with the model provenance.
- [ ] No API tokens, cloud credentials, private plan documents or signed URLs
      in the repository or public `dist/`.
- [ ] Uploaded model files served from a dedicated asset path, not executable
      server directories.
- [ ] Logs include request IDs and generation job IDs, but not secrets or
      sensitive floor-plan contents.
- [ ] Health check wired to Agent 1's actual health endpoint.
- [ ] Backup/retention policy for generated models and provenance metadata.
- [ ] Rollback tested: retain the previous `dist/` and model artifact set.

## 9. Smoke test after deploy

```bash
curl -I https://app.example.com/
curl -s https://api.example.com/api/v1/health   # if provided by Agent 1
```

Then in a browser:

1. Open `/?demo=1` and confirm `GLB · BLENDER`, labels, layers and exports.
2. Block the GLB in devtools and reload; confirm the labelled `THREE.JS ·
   GEOJSON` fallback.
3. Select Central Library, open Interior, switch floors; confirm rooms appear.
4. Select Science Centre and try Interior; confirm the authorization refusal.
5. Submit a live search with the API stopped; confirm an actionable error and
   no fatal page error.
6. Verify WebSocket progress and polling recovery with the network panel.
