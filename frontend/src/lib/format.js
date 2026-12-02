const HTML_ESCAPES = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#039;',
};

export function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => HTML_ESCAPES[char]);
}

export function escapeAttribute(value) {
  return escapeHtml(value).replace(/`/g, '&#096;');
}

export function formatNumber(value, options = {}) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return new Intl.NumberFormat('en', {
    maximumFractionDigits: options.maximumFractionDigits ?? 0,
    minimumFractionDigits: options.minimumFractionDigits ?? 0,
  }).format(value);
}

export function formatMeters(value, options = {}) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 'Unknown';
  const digits = options.digits ?? (value < 10 ? 1 : 0);
  return `${formatNumber(value, { maximumFractionDigits: digits })} m`;
}

export function formatArea(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 'Unknown';
  if (value >= 10000) return `${formatNumber(value / 10000, { maximumFractionDigits: 2 })} ha`;
  return `${formatNumber(value, { maximumFractionDigits: 0 })} m²`;
}

export function formatPercent(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return '—';
  return `${Math.max(0, Math.min(100, Math.round(number)))}%`;
}

export function formatDate(value) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat('en', { dateStyle: 'medium' }).format(date);
}

export function titleCase(value) {
  return String(value ?? '')
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function clampText(value, limit = 120) {
  const text = String(value ?? '');
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text;
}

export function pluralize(count, singular, plural = `${singular}s`) {
  return `${formatNumber(count)} ${count === 1 ? singular : plural}`;
}

export function statusTone(status) {
  const value = String(status ?? '').toLowerCase();
  if (['documented', 'surveyed', 'verified', 'load-bearing', 'authorized'].includes(value)) return 'verified';
  if (['estimated', 'partial', 'incomplete', 'warning'].includes(value)) return 'estimated';
  return 'unknown';
}

export function statusLabel(status) {
  const labels = {
    documented: 'Documented',
    surveyed: 'Surveyed',
    estimated: 'Estimated',
    incomplete: 'Incomplete',
    missing: 'Missing',
    unknown: 'Unknown',
  };
  return labels[String(status ?? '').toLowerCase()] ?? titleCase(status || 'Unknown');
}

export function formatRelativeTime(timestamp, now = Date.now()) {
  if (!timestamp) return '';
  const time = new Date(timestamp).getTime();
  if (!Number.isFinite(time)) return '';
  const seconds = Math.round((time - now) / 1000);
  const formatter = new Intl.RelativeTimeFormat('en', { numeric: 'auto' });
  if (Math.abs(seconds) < 60) return formatter.format(seconds, 'second');
  const minutes = Math.round(seconds / 60);
  if (Math.abs(minutes) < 60) return formatter.format(minutes, 'minute');
  const hours = Math.round(minutes / 60);
  if (Math.abs(hours) < 24) return formatter.format(hours, 'hour');
  return formatter.format(Math.round(hours / 24), 'day');
}
