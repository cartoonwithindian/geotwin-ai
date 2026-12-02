import {
  escapeAttribute,
  escapeHtml,
  formatNumber,
} from '../lib/format.js';
import { confidenceLabel, confidenceTone } from '../lib/contracts.js';
import { safeHref } from './building_panel.js';

export class SourcePanel {
  constructor({ list, badge, statusLabel }) {
    this.list = list;
    this.badge = badge;
    this.statusLabel = statusLabel;
    this.renderEmpty();
  }

  renderEmpty() {
    if (this.list) {
      this.list.innerHTML =
        '<p class="empty-copy">Sources will be listed with retrieved data. Nothing is shown as verified without a source.</p>';
    }
    if (this.badge) {
      this.badge.textContent = '—';
      this.badge.className = 'badge badge-neutral';
    }
  }

  render(project) {
    const sources = project?.sources ?? [];
    if (this.badge) {
      this.badge.textContent = confidenceLabel(project?.confidence).toUpperCase();
      this.badge.className = `badge badge-${confidenceTone(project?.confidence)}`;
    }
    if (this.statusLabel) {
      const warnings = project?.warnings?.length ?? 0;
      this.statusLabel.textContent = warnings
        ? `${formatNumber(warnings)} caveat${warnings === 1 ? '' : 's'}`
        : '';
    }
    if (!this.list) return;
    if (!sources.length) {
      this.list.innerHTML =
        '<p class="empty-copy">No sources were returned. Treat all geometry as unverified.</p>';
      return;
    }
    this.list.innerHTML = `
      <div class="source-stack">
        ${sources
          .slice(0, 12)
          .map(
            (source) => `
              <a class="source-card" href="${escapeAttribute(safeHref(source.url))}" ${
                source.url ? 'target="_blank" rel="noreferrer"' : 'aria-disabled="true"'
              }>
                <span class="source-type">${escapeHtml(source.type)}</span>
                <span class="source-title">${escapeHtml(source.title)}</span>
                <span class="source-meta">
                  ${source.retrievedAt ? escapeHtml(source.retrievedAt) : 'Retrieved date unknown'}
                  ${source.confidence !== null ? ` · ${Math.round(source.confidence * 100)}% match` : ''}
                  ${source.url ? '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3h7v7M13 3 6.5 9.5M11 10v3H3V5h3"/></svg>' : ''}
                </span>
              </a>`,
          )
          .join('')}
      </div>
      ${
        (project.warnings ?? []).length
          ? `<details class="warning-details">
              <summary>Modelling caveats <span>${project.warnings.length}</span></summary>
              ${project.warnings.map((warning) => `<p>${escapeHtml(warning)}</p>`).join('')}
            </details>`
          : ''
      }
      <p class="source-footnote">Confidence reflects source coverage, not a guarantee of physical accuracy.</p>`;
  }
}
