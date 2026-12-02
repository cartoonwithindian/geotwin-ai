import { escapeHtml, formatNumber } from '../lib/format.js';
import { floorSourceLabel } from '../lib/contracts.js';

const PLAN_TONE = {
  authorized: 'verified',
  documented: 'verified',
  estimated: 'estimated',
  missing: 'unknown',
  unknown: 'unknown',
};

export class FloorSelector {
  constructor({ container, badge, onSelect }) {
    this.container = container;
    this.badge = badge;
    this.onSelect = onSelect;
    this.building = null;
    this.selected = 'all';
    this._bind();
    this.renderEmpty();
  }

  _bind() {
    this.container?.addEventListener('click', (event) => {
      const button = event.target.closest('[data-floor-level]');
      if (!button || button.disabled) return;
      const raw = button.dataset.floorLevel;
      this.selected = raw === 'all' ? 'all' : Number(raw);
      this.render(this.building);
      this.onSelect?.(this.selected);
    });
  }

  renderEmpty() {
    if (!this.container) return;
    this.container.innerHTML =
      '<p class="empty-copy">Floor controls activate for buildings with documented or authorized levels.</p>';
    if (this.badge) {
      this.badge.textContent = '—';
      this.badge.className = 'badge badge-neutral';
    }
  }

  render(building) {
    this.building = building;
    if (!this.container) return;
    if (!building) {
      this.renderEmpty();
      return;
    }
    const floors = building.floors ?? [];
    const hasAuthorized = building.interiorAuthorized;
    const planStatus =
      floors.find((floor) => floor.planStatus === 'authorized')?.planStatus ??
      floors[0]?.planStatus ??
      (hasAuthorized ? 'documented' : 'unknown');
    if (this.badge) {
      this.badge.textContent = floorSourceLabel(planStatus);
      this.badge.className =
        planStatus === 'authorized' || planStatus === 'documented'
          ? 'badge badge-good'
          : planStatus === 'estimated'
            ? 'badge badge-warn'
            : 'badge badge-neutral';
    }
    if (!floors.length) {
      this.container.innerHTML = hasAuthorized
        ? '<p class="empty-copy">Interior authorization exists, but no room-level plans were supplied.</p>'
        : `<p class="empty-copy">No documented floor plans for this building. ${
            building.floorsDocumented ? `${escapeHtml(formatNumber(building.floorsDocumented))} floors are known to exist, but their interiors remain unknown.` : ''
          }</p>`;
      return;
    }
    const allDisabled = !hasAuthorized;
    this.container.innerHTML = `
      <div class="floor-list-inner">
        <button class="floor-row ${this.selected === 'all' ? 'is-selected' : ''}" type="button" data-floor-level="all" ${
          allDisabled ? 'disabled' : ''
        }>
          <span class="floor-code">ALL</span>
          <span class="floor-name">All known levels</span>
          <span class="floor-status">${allDisabled ? 'SHELL' : 'STACK'}</span>
        </button>
        ${floors
          .map((floor) => {
            const tone = PLAN_TONE[floor.planStatus] ?? 'unknown';
            const disabled = allDisabled || !['authorized', 'documented'].includes(floor.planStatus);
            const roomCount = floor.rooms.length;
            return `
              <button class="floor-row ${this.selected === floor.level ? 'is-selected' : ''}" type="button"
                data-floor-level="${floor.level}" ${disabled ? 'disabled' : ''}>
                <span class="floor-code">${escapeHtml(floor.level < 0 ? `B${Math.abs(floor.level)}` : floor.level === 0 ? 'G' : `L${floor.level}`)}</span>
                <span class="floor-name">${escapeHtml(floor.name)}</span>
                <span class="floor-meta">
                  ${roomCount ? `${formatNumber(roomCount)} rooms` : 'no rooms'}
                  <i class="status-dot ${tone}" aria-hidden="true"></i>
                </span>
              </button>`;
          })
          .join('')}
      </div>
      <p class="floor-footnote">
        ${hasAuthorized
          ? 'Levels shown from owner-authorised plans. Unknown spaces are omitted.'
          : 'Interior levels are listed for context only; no room geometry is generated without authorisation.'}
      </p>`;
  }

  setSelected(level) {
    this.selected = level;
    if (!this.building) return;
    this.render(this.building);
  }
}
