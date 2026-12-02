const ICONS = {
  sun: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
  moon: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5Z"/></svg>',
  layers: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 12 9 5 9-5M3 16l9 5 9-5"/></svg>',
  reset: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4v6h6"/><path d="M5.5 15a7.5 7.5 0 1 0 1.2-7.4L4 10"/></svg>',
  fullscreen: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 3H3v5M16 3h5v5M8 21H3v-5M16 21h5v-5"/></svg>',
  building: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 21V5h9v16M14 9h5v12M8 8h3M8 12h3M8 16h3M17 13h.01M17 17h.01"/></svg>',
};

const LAYERS = [
  { id: 'walls', label: 'Exterior walls', icon: 'building' },
  { id: 'roof', label: 'Roofs' },
  { id: 'windows', label: 'Windows' },
  { id: 'doors', label: 'Doors' },
  { id: 'interiors', label: 'Interior plans' },
  { id: 'labels', label: 'Labels' },
  { id: 'terrain', label: 'Terrain' },
  { id: 'paths', label: 'Paths' },
  { id: 'grid', label: 'Survey grid' },
];

export class ModelControls {
  constructor({
    container,
    onViewMode,
    onLayer,
    onTheme,
    onReset,
    onFullscreen,
  }) {
    this.container = container;
    this.onViewMode = onViewMode;
    this.onLayer = onLayer;
    this.onTheme = onTheme;
    this.onReset = onReset;
    this.onFullscreen = onFullscreen;
    this.available = false;
    this.viewMode = 'exterior';
    this.theme = 'night';
    this.layers = {};
    this.popoverOpen = false;
    this._render();
    this._bind();
  }

  _render() {
    this.container.innerHTML = `
      <div class="model-controls-inner">
        <div class="control-segment" role="group" aria-label="Display mode">
          <button type="button" class="segment-button is-active" data-view-mode="exterior" title="Show exterior shell">
            Exterior
          </button>
          <button type="button" class="segment-button" data-view-mode="interior" title="Show interior plans">
            Interior
          </button>
        </div>
        <span class="control-divider" aria-hidden="true"></span>
        <button type="button" class="control-button" data-action="layers" aria-haspopup="true" aria-expanded="false" title="Layer visibility">
          ${ICONS.layers}
          <span>Layers</span>
        </button>
        <button type="button" class="control-button" data-action="theme" title="Toggle daylight">
          <span data-theme-icon>${ICONS.sun}</span>
          <span data-theme-label>Day</span>
        </button>
        <button type="button" class="control-button" data-action="reset" title="Reset camera">
          ${ICONS.reset}
          <span>Reset</span>
        </button>
        <button type="button" class="control-button control-icon-only" data-action="fullscreen" title="Fullscreen">
          ${ICONS.fullscreen}
        </button>
        <div class="layers-popover" hidden>
          <div class="layers-popover-heading">
            <span class="eyebrow">Visible layers</span>
            <span class="mono-label">SCENE</span>
          </div>
          ${LAYERS.map(
            (layer) => `
              <label class="layer-toggle">
                <input type="checkbox" data-layer="${layer.id}" checked />
                <span class="layer-check" aria-hidden="true"></span>
                <span>${layer.label}</span>
              </label>`,
          ).join('')}
        </div>
      </div>`;
    this.segmentButtons = [...this.container.querySelectorAll('[data-view-mode]')];
    this.controlButtons = [...this.container.querySelectorAll('[data-action]')];
    this.popover = this.container.querySelector('.layers-popover');
    this.layerInputs = [...this.container.querySelectorAll('[data-layer]')];
    this._setDisabled(!this.available);
  }

  _bind() {
    this.container.addEventListener('click', (event) => {
      const modeButton = event.target.closest('[data-view-mode]');
      if (modeButton) {
        this.setViewMode(modeButton.dataset.viewMode);
        this.onViewMode?.(modeButton.dataset.viewMode);
        return;
      }
      const action = event.target.closest('[data-action]')?.dataset.action;
      if (!action) return;
      if (action === 'layers') {
        this.setPopover(!this.popoverOpen);
      } else if (action === 'theme') {
        const next = this.theme === 'night' ? 'day' : 'night';
        this.onTheme?.(next);
      } else if (action === 'reset') {
        this.onReset?.();
      } else if (action === 'fullscreen') {
        this.onFullscreen?.();
      }
    });
    this.layerInputs.forEach((input) => {
      input.addEventListener('change', () => {
        this.layers[input.dataset.layer] = input.checked;
        this.onLayer?.(input.dataset.layer, input.checked);
      });
    });
    this._onDocumentClick = (event) => {
      if (!this.popoverOpen) return;
      if (!this.container.contains(event.target)) this.setPopover(false);
    };
    document.addEventListener('click', this._onDocumentClick);
  }

  setViewMode(mode) {
    this.viewMode = mode === 'interior' ? 'interior' : 'exterior';
    this.segmentButtons?.forEach((button) => {
      const active = button.dataset.viewMode === this.viewMode;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-pressed', String(active));
    });
  }

  setTheme(theme) {
    this.theme = theme === 'day' ? 'day' : 'night';
    const icon = this.container.querySelector('[data-theme-icon]');
    const label = this.container.querySelector('[data-theme-label]');
    if (icon) icon.innerHTML = this.theme === 'night' ? ICONS.sun : ICONS.moon;
    if (label) label.textContent = this.theme === 'night' ? 'Day' : 'Night';
  }

  updateLayers(layers) {
    this.layers = { ...layers };
    this.layerInputs?.forEach((input) => {
      const layer = input.dataset.layer;
      input.checked = this.layers[layer] !== false;
    });
  }

  setPopover(open) {
    this.popoverOpen = Boolean(open);
    if (this.popover) this.popover.hidden = !this.popoverOpen;
    const trigger = this.container.querySelector('[data-action="layers"]');
    trigger?.setAttribute('aria-expanded', String(this.popoverOpen));
  }

  setAvailable(available) {
    this.available = Boolean(available);
    this._setDisabled(!this.available);
  }

  _setDisabled(disabled) {
    this.segmentButtons?.forEach((button) => {
      button.disabled = disabled;
    });
    this.controlButtons?.forEach((button) => {
      const action = button.dataset.action;
      button.disabled = disabled && !['theme', 'fullscreen'].includes(action);
    });
    if (disabled) this.setPopover(false);
  }

  sync({ viewMode, theme, layers, available }) {
    if (viewMode) this.setViewMode(viewMode);
    if (theme) this.setTheme(theme);
    if (layers) this.updateLayers(layers);
    if (typeof available === 'boolean') this.setAvailable(available);
  }

  destroy() {
    document.removeEventListener('click', this._onDocumentClick);
  }
}
