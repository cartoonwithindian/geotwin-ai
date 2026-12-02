import { PROGRESS_STEPS, normaliseStage, normaliseStep } from '../lib/contracts.js';
import { escapeHtml, formatPercent } from '../lib/format.js';

const STAGE_INDEX = {
  queued: -1,
  location_identified: 0,
  research_started: 0,
  research_complete: 1,
  geo_data_loaded: 2,
  buildings_identified: 3,
  geometry_started: 4,
  geometry_generating: 4,
  model_exported: 5,
  model_ready: 6,
  model_loaded: 6,
  done: 6,
};

const STAGE_LABELS = {
  queued: 'Queued',
  location_identified: 'Location identified',
  research_started: 'Researching context',
  research_complete: 'Research complete',
  geo_data_loaded: 'Geographic data loaded',
  buildings_identified: 'Buildings identified',
  geometry_started: 'Geometry generation started',
  geometry_generating: 'Generating geometry',
  model_exported: 'Model exported',
  model_ready: 'Model ready',
  model_loaded: 'Model loaded',
  done: 'Complete',
  failed: 'Reconstruction failed',
};

export class ProgressPanel {
  constructor({ container, steps, bar, percent, heading, track }) {
    this.container = steps;
    this.bar = bar;
    this.percentEl = percent;
    this.heading = heading;
    this.track = track;
    this.completed = new Set();
    this.messages = new Map();
    this.stage = 'queued';
    this.percent = 0;
    this.failed = false;
    this.reset();
  }

  reset() {
    this.completed = new Set();
    this.messages = new Map();
    this.stage = 'queued';
    this.percent = 0;
    this.failed = false;
    this.render();
  }

  set(title) {
    if (this.heading) this.heading.textContent = title;
  }

  update({ stage, percent, message, status } = {}) {
    const normal = normaliseStage(stage) ?? this.stage;
    if (normal && normal !== 'warning') this.stage = normal;
    if (normal === 'failed' || status === 'failed' || status === 'error') this.failed = true;
    if (typeof percent === 'number' && Number.isFinite(percent)) {
      this.percent = Math.max(this.percent, Math.min(100, percent));
    }
    if (message) this.messages.set(normal, message);
    const index = STAGE_INDEX[normal];
    if (typeof index === 'number') {
      if (normal === 'model_loaded' || normal === 'done') {
        for (let i = 0; i < PROGRESS_STEPS.length; i += 1) this.completed.add(i);
      } else if (normal === 'model_ready') {
        for (let i = 0; i < 6; i += 1) this.completed.add(i);
      } else if (index >= 0) {
        for (let i = 0; i < index; i += 1) this.completed.add(i);
      }
    }
    if (normal === 'failed') this.percent = Math.max(this.percent, 1);
    this.render();
  }

  markComplete() {
    for (let i = 0; i < PROGRESS_STEPS.length; i += 1) this.completed.add(i);
    this.stage = 'model_loaded';
    this.percent = 100;
    this.failed = false;
    this.render();
  }

  currentIndex() {
    if (this.stage === 'model_loaded' || this.stage === 'done') return PROGRESS_STEPS.length;
    if (this.stage === 'model_ready') return 6;
    const index = STAGE_INDEX[this.stage];
    return typeof index === 'number' ? index : -1;
  }

  render() {
    if (!this.container) return;
    const current = this.currentIndex();
    this.container.innerHTML = PROGRESS_STEPS.map((step, index) => {
      const done = this.completed.has(index);
      const active = !done && index === current;
      const state = done ? 'complete' : active ? 'active' : 'pending';
      const failure = this.failed && active;
      const detail = this.messages.get(step.id) ?? step.detail;
      return `
        <li class="progress-step" data-state="${failure ? 'failed' : state}">
          <span class="step-marker" aria-hidden="true">
            ${done ? '<svg viewBox="0 0 16 16"><path d="m3.5 8 3 3 6-6"/></svg>' : failure ? '!' : index + 1}
          </span>
          <span class="step-copy">
            <span class="step-label">${escapeHtml(step.label)}</span>
            <span class="step-detail">${escapeHtml(detail)}</span>
          </span>
          <span class="step-state">${failure ? 'FAILED' : done ? 'DONE' : active ? 'LIVE' : ''}</span>
        </li>`;
    }).join('');
    const percent = this.failed ? Math.max(1, this.percent) : this.percent;
    if (this.bar) {
      this.bar.style.width = `${percent}%`;
      this.bar.classList.toggle('is-failed', this.failed);
    }
    if (this.percentEl) this.percentEl.textContent = formatPercent(percent);
    if (this.track) {
      this.track.setAttribute('aria-valuenow', String(Math.round(percent)));
      this.track.classList.toggle('is-failed', this.failed);
    }
    if (this.heading) {
      this.heading.textContent = STAGE_LABELS[this.stage] ?? 'Reconstruction pipeline';
    }
  }
}
