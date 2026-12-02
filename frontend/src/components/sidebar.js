import {
  formatNumber,
  escapeHtml,
  statusLabel,
  statusTone,
} from '../lib/format.js';
import { confidenceLabel, confidenceTone } from '../lib/contracts.js';

const STATUS_ICONS = {
  verified: '<svg viewBox="0 0 16 16"><path d="m3 8.4 3 3L13 5"/></svg>',
  estimated: '<svg viewBox="0 0 16 16"><path d="M8 2v7M8 12.4v.2"/></svg>',
  unknown: '<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="5.5"/><path d="M6.5 6.4a1.6 1.6 0 1 1 2.1 1.5c-.4.2-.6.5-.6 1M8 11.4v.2"/></svg>',
};

export class Sidebar {
  constructor({
    list,
    count,
    summary,
    title,
    subtitle,
    stats,
    modeBadge,
    onSelectBuilding,
  }) {
    this.list = list;
    this.count = count;
    this.summary = summary;
    this.title = title;
    this.subtitle = subtitle;
    this.stats = stats;
    this.modeBadge = modeBadge;
    this.onSelectBuilding = onSelectBuilding;
    this.selectedId = null;
    this.project = null;
    this.mode = 'idle';
    this._bind();
  }

  _bind() {
    this.list?.addEventListener('click', (event) => {
      const button = event.target.closest('[data-building-id]');
      if (!button) return;
      const id = button.dataset.buildingId;
      this.setSelected(id);
      this.onSelectBuilding?.(id);
    });
  }

  setMode(mode) {
    this.mode = mode;
    if (!this.modeBadge) return;
    if (mode === 'demo') {
      this.modeBadge.textContent = 'DEMO DATA';
      this.modeBadge.className = 'badge badge-warn';
    } else if (mode === 'live') {
      this.modeBadge.textContent = 'LIVE PROJECT';
      this.modeBadge.className = 'badge badge-good';
    } else {
      this.modeBadge.textContent = 'NO PROJECT';
      this.modeBadge.className = 'badge badge-neutral';
    }
  }

  setLoading(label = 'Researching location…') {
    this.setMode('live');
    if (this.title) this.title.textContent = 'Researching place';
    if (this.subtitle) {
      this.subtitle.textContent = 'Resolving geography, building footprints and documented architecture.';
    }
    if (this.stats) this.stats.hidden = true;
    if (this.summary) this.summary.classList.add('is-loading');
    this.list.innerHTML = `<div class="skeleton-lines" aria-hidden="true"><span></span><span></span><span></span></div>`;
    this.count.textContent = '—';
    if (label) this.subtitle.dataset.loading = label;
  }

  reset() {
    this.project = null;
    this.selectedId = null;
    this.setMode('idle');
    this.summary?.classList.remove('is-loading');
    if (this.title) this.title.textContent = 'Awaiting a location';
    if (this.subtitle) {
      this.subtitle.textContent =
        'Enter a place to research its footprint, documented architecture and context.';
    }
    if (this.stats) {
      this.stats.hidden = true;
      this.stats.innerHTML = '';
    }
    if (this.count) this.count.textContent = '0';
    if (this.list) {
      this.list.innerHTML =
        '<p class="empty-copy">Buildings appear once research has identified footprints.</p>';
    }
  }

  renderProject(project, { isDemo = false } = {}) {
    this.project = project;
    this.setMode(isDemo ? 'demo' : 'live');
    this.summary?.classList.remove('is-loading');
    const locationName = project.location?.displayName || project.location?.name || 'Untitled location';
    if (this.title) this.title.textContent = locationName;
    if (this.subtitle) {
      const address = project.location?.address;
      const coords =
        Number.isFinite(project.location?.lat) && Number.isFinite(project.location?.lon)
          ? `${project.location.lat.toFixed(4)}°, ${project.location.lon.toFixed(4)}°`
          : '';
      this.subtitle.textContent =
        address ||
        coords ||
        (isDemo
          ? 'Synthetic demonstration dataset. Geometry is estimated unless explicitly labelled.'
          : 'Geographic research complete. Model geometry is labelled by provenance.');
    }
    this.renderStats(project, isDemo);
    this.renderBuildings(project);
  }

  renderStats(project, isDemo) {
    if (!this.stats) return;
    const documentedFloors = project.buildings.reduce(
      (sum, building) => sum + (building.floorsDocumented ?? building.floors.length ?? 0),
      0,
    );
    const sourceCount = project.sources?.length ?? 0;
    const conf = project.confidence;
    this.stats.hidden = false;
    this.stats.innerHTML = `
      <div class="stat">
        <span class="stat-value">${formatNumber(project.buildings.length)}</span>
        <span class="stat-label">Buildings</span>
      </div>
      <div class="stat">
        <span class="stat-value">${documentedFloors ? formatNumber(documentedFloors) : '—'}</span>
        <span class="stat-label">Known floors</span>
      </div>
      <div class="stat">
        <span class="stat-value">${sourceCount ? formatNumber(sourceCount) : '—'}</span>
        <span class="stat-label">Sources</span>
      </div>
      <div class="stat">
        <span class="stat-value">${escapeHtml(confidenceLabel(conf))}</span>
        <span class="stat-label">${isDemo ? 'Demo confidence' : 'Confidence'}</span>
      </div>`;
  }

  renderBuildings(project) {
    if (!this.list) return;
    const buildings = project.buildings ?? [];
    if (this.count) this.count.textContent = formatNumber(buildings.length);
    if (!buildings.length) {
      this.list.innerHTML =
        '<p class="empty-copy">No building footprints were returned. The location may be too broad or the research incomplete.</p>';
      return;
    }
    this.list.innerHTML = buildings
      .map((building) => this.buildingItem(building))
      .join('');
    if (this.selectedId) this.setSelected(this.selectedId);
  }

  buildingItem(building) {
    const tone = statusTone(building.geometryStatus);
    const floorCount = building.floorsDocumented ?? building.floorsTotal;
    const authorized = building.interiorAuthorized;
    return `
      <button type="button" class="building-row" data-building-id="${escapeHtml(building.id)}" aria-pressed="${this.selectedId === building.id}">
        <span class="building-status status-dot ${tone}" aria-hidden="true"></span>
        <span class="building-row-copy">
          <span class="building-name">${escapeHtml(building.name)}</span>
          <span class="building-meta">
            ${escapeHtml(statusLabel(building.geometryStatus))}
            ${floorCount ? ` · ${formatNumber(floorCount)} floors` : ''}
            ${authorized ? ' · authorised interior' : ''}
          </span>
        </span>
        <span class="building-confidence ${confidenceTone(building.confidence)}">${escapeHtml(
          building.confidence !== null ? `${Math.round(building.confidence * 100)}%` : '—',
        )}</span>
        <svg class="row-chevron" viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3 5 5-5 5"/></svg>
      </button>`;
  }

  setSelected(id) {
    this.selectedId = id;
    this.list?.querySelectorAll('[data-building-id]').forEach((row) => {
      const selected = row.dataset.buildingId === id;
      row.classList.toggle('is-selected', selected);
      row.setAttribute('aria-pressed', String(selected));
    });
  }

  setSelectedFromViewer(id) {
    if (this.selectedId === id) return;
    this.setSelected(id);
    if (!id) return;
    const row = this.list?.querySelector(`[data-building-id="${CSS.escape?.(id) ?? id}"]`);
    row?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
  }

  setStatusIcon(tone) {
    return STATUS_ICONS[tone] ?? STATUS_ICONS.unknown;
  }
}
