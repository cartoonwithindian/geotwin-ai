import {
  escapeAttribute,
  escapeHtml,
  formatMeters,
  formatNumber,
  statusLabel,
  statusTone,
} from '../lib/format.js';
import { confidenceLabel, confidenceTone } from '../lib/contracts.js';

export class BuildingPanel {
  constructor({ container, onFocus }) {
    this.container = container;
    this.onFocus = onFocus;
    this.building = null;
    this.summary = null;
    this._bind();
    this.renderEmpty();
  }

  _bind() {
    this.container?.addEventListener('click', (event) => {
      const focus = event.target.closest('[data-action="focus"]');
      if (focus && this.building) this.onFocus?.(this.building.id);
    });
  }

  renderEmpty() {
    if (!this.container) return;
    this.container.innerHTML = `
      <div class="selection-empty">
        <span class="selection-cross" aria-hidden="true"></span>
        <p>Select a building in the viewport or hierarchy to inspect its documented and estimated attributes.</p>
      </div>`;
  }

  render(building, summary = null) {
    this.building = building;
    this.summary = summary;
    if (!this.container) return;
    if (!building) {
      this.renderEmpty();
      return;
    }
    const tone = statusTone(building.geometryStatus);
    const heightEstimated = building.heightEstimated || !Number.isFinite(building.height);
    const floors = building.floorsDocumented ?? building.floorsTotal;
    const extents = summary?.bounds;
    const sources = building.sources ?? [];
    const warnings = building.warnings ?? [];
    const interiorNote = building.interiorAuthorized
      ? `<div class="note note-verified"><span class="status-dot verified"></span><span><strong>Interior documentation authorised.</strong> ${escapeHtml(
          building.interiorAuthorization?.basis ?? building.interiorAuthorization?.document_ref ?? 'Supplied by owner',
        )}</span></div>`
      : `<div class="note"><span class="status-dot unknown"></span><span><strong>Interior unknown.</strong> No authorised floor-plan documentation was supplied.</span></div>`;

    this.container.innerHTML = `
      <div class="building-header">
        <div class="building-kicker">
          <span class="status-dot ${tone}" aria-hidden="true"></span>
          <span>${escapeHtml(statusLabel(building.geometryStatus))} footprint</span>
          <span class="confidence-chip ${confidenceTone(building.confidence)}">${escapeHtml(
            confidenceLabel(building.confidence),
          )}</span>
        </div>
        <h2>${escapeHtml(building.name)}</h2>
        <p class="building-coordinate mono-label">
          ${summary?.center ? `X ${summary.center.x.toFixed(1)} · Z ${summary.center.z.toFixed(1)}` : 'LOCAL ENU'}
        </p>
      </div>
      <div class="metric-grid">
        <div class="metric">
          <span class="metric-label">Height</span>
          <span class="metric-value">${formatMeters(building.height)}${heightEstimated ? '<i class="estimate-mark">EST</i>' : ''}</span>
        </div>
        <div class="metric">
          <span class="metric-label">Floors</span>
          <span class="metric-value">${floors ? formatNumber(floors) : '—'}</span>
        </div>
        <div class="metric">
          <span class="metric-label">Floor height</span>
          <span class="metric-value">${formatMeters(building.floorHeight)}</span>
        </div>
        <div class="metric">
          <span class="metric-label">Footprint extent</span>
          <span class="metric-value">${
            extents
              ? `${formatNumber(extents.width, { maximumFractionDigits: 0 })} × ${formatNumber(extents.depth, {
                  maximumFractionDigits: 0,
                })} m`
              : '—'
          }</span>
        </div>
        <div class="metric">
          <span class="metric-label">Roof</span>
          <span class="metric-value capitalize">${escapeHtml(building.roofType)}</span>
        </div>
        <div class="metric">
          <span class="metric-label">Year</span>
          <span class="metric-value">${building.yearBuilt ?? 'Unknown'}</span>
        </div>
      </div>
      ${interiorNote}
      ${
        warnings.length
          ? `<div class="warning-stack">
              <span class="eyebrow">Modelling caveats</span>
              ${warnings.slice(0, 3).map((warning) => `<p>${escapeHtml(warning)}</p>`).join('')}
            </div>`
          : ''
      }
      ${
        sources.length
          ? `<div class="building-sources">
              <span class="eyebrow">Building sources</span>
              ${sources
                .slice(0, 3)
                .map(
                  (source) => `
                    <a class="mini-source" href="${escapeAttribute(safeHref(source.url))}" target="_blank" rel="noreferrer">
                      <span>${escapeHtml(source.title)}</span>
                      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3h7v7M13 3 6.5 9.5M11 10v3H3V5h3"/></svg>
                    </a>`,
                )
                .join('')}
            </div>`
          : ''
      }
      <div class="building-actions">
        <button type="button" class="button button-small" data-action="focus">
          <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="6"/><path d="M10 2v3M10 15v3M2 10h3M15 10h3"/></svg>
          Frame building
        </button>
      </div>`;
  }
}

export function safeHref(url) {
  const value = String(url ?? '').trim();
  if (/^https?:\/\//i.test(value)) return value;
  return '#';
}
