import { createApp } from './app.js';
import './styles/main.css';
import './styles/viewer.css';
import './styles/components.css';

const root = document.getElementById('app');
const app = createApp(root);

app.start().catch((error) => {
  console.error('[GeoTwin] Failed to start', error);
  const fallback = document.createElement('div');
  fallback.className = 'fatal-error';
  fallback.innerHTML = `
    <h1>GeoTwin could not start</h1>
    <p>${escapeHtml(error?.message || 'Unknown startup error')}</p>
    <button type="button" onclick="location.reload()">Reload</button>
  `;
  document.body.append(fallback);
});

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#039;',
  }[char]));
}

if (import.meta.hot) {
  import.meta.hot.dispose(() => {
    app.destroy();
  });
}
