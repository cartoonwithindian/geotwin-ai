import { GeoTwinApi, ApiError } from './api.js';
import { ProjectSocket } from './websocket.js';
import { GeoTwinViewer } from './viewer/viewer.js';
import { SearchController } from './components/search.js';
import { ProgressPanel } from './components/progress.js';
import { Sidebar } from './components/sidebar.js';
import { BuildingPanel } from './components/building_panel.js';
import { FloorSelector } from './components/floor_selector.js';
import { SourcePanel } from './components/source_panel.js';
import { ModelControls } from './components/model_controls.js';
import {
  extractInitialJob,
  getBuildings,
  isJobReady,
  normaliseBuilding,
  normaliseJobStatus,
  normaliseModelJob,
  normaliseProgressEvent,
  normaliseProject,
  normaliseResearchReport,
  normaliseSources,
  normaliseStage,
  PROGRESS_STEPS,
  stagePercent,
} from './lib/contracts.js';
import { localFootprintFromEnu, metadataFromGeometrySpec } from './lib/spec.js';
import { escapeAttribute, escapeHtml, formatMeters, formatNumber, formatPercent, titleCase } from './lib/format.js';
import { getRuntimeConfig, resolveAssetUrl } from './lib/urls.js';
import {
  demoEnvironmentFromMetadata,
  demoJobFromMetadata,
  projectFromMetadata,
  resolveDocumentFile,
} from './demo/demo.js';

const DEMO_METADATA = '/models/demo/metadata.json';
const JOB_STAGE_BY_PROGRESS = [
  [10, 'queued'],
  [20, 'location_identified'],
  [32, 'research_complete'],
  [44, 'geo_data_loaded'],
  [55, 'buildings_identified'],
  [72, 'geometry_generating'],
  [89, 'model_exported'],
  [96, 'model_ready'],
  [100, 'model_loaded'],
];

function inferJobStage(job) {
  if (!job) return 'queued';
  if (job.stage) return normaliseStage(job.stage);
  const status = normaliseJobStatus(job.status);
  if (status === 'failed') return 'failed';
  if (status === 'ready' || status === 'partial') return 'model_ready';
  if (status === 'queued') return 'queued';
  const percent = Number(job.progress) || 0;
  return JOB_STAGE_BY_PROGRESS.find(([threshold]) => percent <= threshold)?.[1] ?? 'geometry_generating';
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function uniqueWarnings(...collections) {
  return [...new Set(collections.flat().filter(Boolean).map(String))];
}

function stageLabel(stage) {
  const found = PROGRESS_STEPS.find((step) => step.id === normaliseStage(stage));
  if (found) return found.label;
  const labels = {
    queued: 'Queued',
    research_started: 'Research started',
    model_ready: 'Preparing viewer',
    failed: 'Reconstruction failed',
  };
  return labels[normaliseStage(stage)] ?? titleCase(stage ?? 'working');
}

export class GeoTwinApp {
  constructor(root) {
    if (!root) throw new Error('GeoTwinApp requires a root element.');
    this.root = root;
    this.$ = (selector) => root.querySelector(selector);
    this.config = getRuntimeConfig();
    this.api = new GeoTwinApi({
      baseUrl: this.config.apiBaseUrl,
      apiKey: this.config.apiKey,
    });
    this.state = {
      token: 0,
      project: null,
      job: null,
      socket: null,
      pollTimer: null,
      pollDelay: this.config.pollIntervalMs || 2500,
      modelAbort: null,
      phase: 'idle',
      mode: 'live',
      modelLoaded: false,
      loadingKey: null,
      loadedKey: null,
      selectedBuildingId: null,
      selectedFloor: 'all',
      viewMode: 'exterior',
      theme: 'day',
      lastPercent: 0,
      lastJobProgress: 0,
      startupErrorShown: false,
    };
    this.started = false;
    this.toastTimers = new Set();
  }

  async start() {
    if (this.started) return;
    this.started = true;
    this._createViewer();
    this._createComponents();
    this._bindGlobalEvents();
    this._renderExportLinks(null);
    this.progressPanel.reset();
    this._setTheme(this._readStoredTheme(), { silent: true });
    this.search.renderExampleChips(this.$('#example-chips'), (value) => this.search.setValue(value));
    this._syncControls();
    this._setConnection('idle', 'Standby');
    this.root.classList.add('is-ready');
    if (new URLSearchParams(location.search).get('demo') === '1') {
      await this.loadDemo();
    }
  }

  _createViewer() {
    try {
      this.viewer = new GeoTwinViewer(this.$('#viewport'), {
        onSelect: (id, summary) => this._handleViewerSelection(id, summary),
        onError: (message) => {
          if (message) this.showViewerNotice(message);
        },
        onFps: (fps) => {
          const target = this.$('#status-fps');
          if (target) target.textContent = `${fps} FPS`;
        },
        onThemeChange: (mode) => {
          this.state.theme = mode;
          this.modelControls?.setTheme(mode);
          this._storeTheme(mode);
        },
        onLayerChange: (layers) => {
          this.modelControls?.updateLayers(layers);
        },
        onFullscreenChange: (fullscreen) => this._setFullscreenUI(fullscreen),
      });
    } catch (error) {
      this.viewer = null;
      this.showViewerNotice(
        `WebGL could not be initialised. ${error?.message ?? 'This browser may not support 3D graphics.'}`,
      );
    }
  }

  _createComponents() {
    this.search = new SearchController({
      form: this.$('#search-form'),
      input: this.$('#search-input'),
      submit: this.$('#search-submit'),
      hint: this.$('#search-hint'),
      onSubmit: (query) => this.handleSearch(query),
    });

    this.progressPanel = new ProgressPanel({
      container: this.$('#progress-steps'),
      steps: this.$('#progress-steps'),
      bar: this.$('#progress-bar'),
      percent: this.$('#progress-percent'),
      heading: this.$('#progress-heading'),
      track: this.$('.progress-track'),
    });

    this.sidebar = new Sidebar({
      list: this.$('#building-list'),
      count: this.$('#building-count'),
      summary: this.$('#project-summary'),
      title: this.$('#project-heading'),
      subtitle: this.$('#project-subtitle'),
      stats: this.$('#project-stats'),
      modeBadge: this.$('#project-mode-badge'),
      onSelectBuilding: (id) => {
        this.viewer?.selectBuilding(id, { focus: true });
      },
    });

    this.buildingPanel = new BuildingPanel({
      container: this.$('#building-panel'),
      onFocus: (id) => this.viewer?.focusBuilding(id),
    });

    this.floorSelector = new FloorSelector({
      container: this.$('#floor-list'),
      badge: this.$('#floor-source-badge'),
      onSelect: (level) => this._selectFloor(level),
    });

    this.sourcePanel = new SourcePanel({
      list: this.$('#source-list'),
      badge: this.$('#confidence-badge'),
    });

    this.modelControls = new ModelControls({
      container: this.$('#model-controls'),
      onViewMode: (mode) => this._setViewMode(mode),
      onLayer: (layer, visible) => this.viewer?.setLayer(layer, visible),
      onTheme: (theme) => this._setTheme(theme),
      onReset: () => this.viewer?.resetCamera(),
      onFullscreen: () => this.toggleFullscreen(),
    });
    this.modelControls.setTheme(this.state.theme);
    this.modelControls.updateLayers(this.viewer?.getLayerState() ?? {});
    this.modelControls.setAvailable(false);
  }

  _bindGlobalEvents() {
    this.$('#demo-button')?.addEventListener('click', () => this.loadDemo());
    this.$('#examples-toggle')?.addEventListener('click', () => {
      const chips = this.$('#example-chips');
      if (chips) chips.hidden = !chips.hidden;
    });
    this.$('#sidebar-toggle')?.addEventListener('click', () => this._toggleMobilePanel('sidebar'));
    this.$('#inspector-toggle')?.addEventListener('click', () => this._toggleMobilePanel('inspector'));
    this.$('#inspector-close')?.addEventListener('click', () => this._closeMobilePanels());
    this.$('#drawer-scrim')?.addEventListener('click', () => this._closeMobilePanels());
    this.$('#viewer-error-close')?.addEventListener('click', () => this.hideViewerNotice());
    this.$('#fullscreen-button')?.addEventListener('click', () => this.toggleFullscreen());
    this.$('#help-button')?.addEventListener('click', () => this._toggleHelp(true));
    this.$('#help-close')?.addEventListener('click', () => this._toggleHelp(false));
    this.$('#help-modal')?.addEventListener('click', (event) => {
      if (event.target === this.$('#help-modal')) this._toggleHelp(false);
    });
    this._onKeydown = (event) => {
      const tag = document.activeElement?.tagName;
      const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(tag) || document.activeElement?.isContentEditable;
      if (event.key === 'Escape') {
        this._closeMobilePanels();
        this._toggleHelp(false);
        return;
      }
      if (event.key === '/' && !typing) {
        event.preventDefault();
        this.search.focus();
      }
      if (event.key.toLowerCase() === 'f' && !typing && (event.metaKey || event.ctrlKey) === false) {
        if (this.state.modelLoaded) {
          event.preventDefault();
          this.toggleFullscreen();
        }
      }
    };
    document.addEventListener('keydown', this._onKeydown);
    this._onResize = () => this.viewer?.resize();
    window.addEventListener('resize', this._onResize);
    this._onOnline = () => this._setConnection('idle', 'Online');
    this._onOffline = () => this._setConnection('error', 'Offline');
    window.addEventListener('online', this._onOnline);
    window.addEventListener('offline', this._onOffline);
    window.addEventListener('beforeunload', () => this.destroy());
    document.addEventListener('fullscreenchange', () => this._setFullscreenUI(Boolean(document.fullscreenElement)));
  }

  _readStoredTheme() {
    try {
      const stored = localStorage.getItem('geotwin.theme');
      if (stored === 'day' || stored === 'night') return stored;
    } catch {
      // storage may be unavailable
    }
    return 'day';
  }

  _storeTheme(theme) {
    try {
      localStorage.setItem('geotwin.theme', theme);
    } catch {
      // no-op
    }
  }

  _setTheme(theme, { silent = false } = {}) {
    this.state.theme = theme === 'day' ? 'day' : 'night';
    this.viewer?.setDayNight(this.state.theme);
    this.modelControls?.setTheme(this.state.theme);
    this._storeTheme(this.state.theme);
    if (!silent) this._syncControls();
  }

  toggleFullscreen() {
    return this.viewer?.toggleFullscreen();
  }

  _setFullscreenUI(fullscreen) {
    const button = this.$('#fullscreen-button');
    if (!button) return;
    button.classList.toggle('is-active', Boolean(fullscreen));
    button.setAttribute('aria-label', fullscreen ? 'Exit fullscreen' : 'Toggle fullscreen');
    this.viewer?.resize();
  }

  _toggleHelp(open) {
    const dialog = this.$('#help-modal');
    if (!dialog) return;
    if (open) {
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.setAttribute('open', '');
    } else if (typeof dialog.close === 'function') {
      dialog.close();
    } else {
      dialog.removeAttribute('open');
    }
  }

  _toggleMobilePanel(panel) {
    const app = this.root;
    const target = panel === 'sidebar' ? '#sidebar' : '#inspector';
    const isOpen = app.classList.contains(`drawer-${panel}`);
    this._closeMobilePanels();
    if (!isOpen) {
      app.classList.add(`drawer-${panel}`, 'drawer-open');
      const scrim = this.$('#drawer-scrim');
      if (scrim) scrim.hidden = false;
      this.$(target)?.setAttribute('aria-hidden', 'false');
      const toggle = panel === 'sidebar' ? this.$('#sidebar-toggle') : this.$('#inspector-toggle');
      toggle?.setAttribute('aria-expanded', 'true');
    }
  }

  _closeMobilePanels() {
    const wasOpen = this.root.classList.contains('drawer-open');
    this.root.classList.remove('drawer-open', 'drawer-sidebar', 'drawer-inspector');
    const scrim = this.$('#drawer-scrim');
    if (scrim) scrim.hidden = true;
    this.$('#sidebar-toggle')?.setAttribute('aria-expanded', 'false');
    this.$('#inspector-toggle')?.setAttribute('aria-expanded', 'false');
    this.$('#sidebar')?.setAttribute('aria-hidden', 'true');
    this.$('#inspector')?.setAttribute('aria-hidden', 'true');
    if (wasOpen) this.viewer?.resize();
  }

  _setConnection(kind, label) {
    const pill = this.$('#connection-status');
    const labelEl = this.$('#connection-label');
    if (!pill || !labelEl) return;
    pill.dataset.state = kind;
    labelEl.textContent = label;
  }

  _setViewMode(mode) {
    if (mode === 'interior') {
      const selectedId = this.state.selectedBuildingId;
      const building = this.state.project?.buildings?.find(
        (item) => item.id === selectedId,
      );
      if (!selectedId) {
        this.modelControls?.setViewMode('exterior');
        this.showToast('Select a building with an authorized interior plan first.', {
          tone: 'warn',
        });
        return;
      }
      if (!building?.interiorAuthorized) {
        this.modelControls?.setViewMode('exterior');
        this.showToast(
          `Interior plans for ${building?.name ?? 'this building'} are not authorized or supplied. Only documented, owner-approved plans are shown.`,
          { tone: 'warn' },
        );
        return;
      }
    }
    this.state.viewMode = mode;
    this.viewer?.setViewMode(mode);
    this.modelControls?.setViewMode(mode);
    this._syncControls();
  }

  _syncControls() {
    if (!this.modelControls) return;
    this.modelControls.sync({
      viewMode: this.state.viewMode,
      theme: this.state.theme,
      layers: this.viewer?.getLayerState() ?? {},
      available: Boolean(this.viewer?.loaded && this.state.modelLoaded),
    });
  }

  async handleSearch(query) {
    if (!this.viewer) {
      this.showToast('3D viewer is unavailable. Enable WebGL and reload.', { tone: 'error' });
      return;
    }
    const token = this._beginNewWork();
    this.state.mode = 'live';
    this._setConnection('connecting', 'Connecting');
    this.search.setValue(query);
    this.search.setBusy(true);
    this._prepareForLoading();
    this.sidebar.setLoading('Submitting research request…');
    this.progressPanel.update({
      stage: 'queued',
      percent: 2,
      message: 'Submitting project to the research service',
    });
    this._showLoading({
      title: 'Locating place',
      message: 'The research service is resolving the location and gathering source material.',
      percent: 2,
      stage: 'queued',
    });

    try {
      const project = await this.api.createProject({ query }, { signal: this.state.abort.signal });
      if (token !== this.state.token) return;
      this.state.project = project;
      this._applyProject(project);
      this.progressPanel.update({
        stage: 'research_started',
        percent: 6,
        message: `Project created for ${project.location?.name ?? query}`,
      });
      this._showLoading({
        title: 'Project created',
        message: 'Starting research on footprints, building heights and available architecture.',
        percent: 6,
        stage: 'location_identified',
      });
      this._connectSocket(project.id, token);
      const initialJob = extractInitialJob(project);
      if (initialJob?.id) {
        await this._handleJob(initialJob, token);
        return;
      }
      await this.api.startResearch(project.id, { signal: this.state.abort.signal });
      if (token !== this.state.token) return;
      const researched = await this._awaitResearch(project.id, token);
      if (!researched || token !== this.state.token) return;
      this.state.project = researched;
      this._applyProject(researched);
      await this._generateModel(researched.id, token);
    } catch (error) {
      if (token !== this.state.token) return;
      this._handleStartupError(error);
    } finally {
      if (token === this.state.token) {
        this.search.setBusy(false);
      }
    }
  }

  async _awaitResearch(projectId, token) {
    const startedAt = Date.now();
    let delay = Math.max(1000, Math.min(this.state.pollDelay, 3000));
    for (;;) {
      if (token !== this.state.token) return null;
      let status;
      try {
        status = await this.api.getResearchStatus(projectId, {
          signal: this.state.abort.signal,
        });
      } catch (error) {
        if (token !== this.state.token) return null;
        if (error?.status === 404) throw error;
        delay = Math.min(12000, Math.round(delay * 1.5));
        this._setConnection('polling', 'Polling');
        await sleep(delay);
        continue;
      }
      if (token !== this.state.token) return null;
      const state = String(status?.status ?? '').toLowerCase();
      const stage = normaliseStage(status?.stage) ?? 'research_started';
      const percent = Math.max(this.state.lastPercent, Number(status?.progress) || 0);
      this.state.lastPercent = percent;
      this.progressPanel.update({
        stage,
        percent,
        message: stageLabel(stage),
      });
      this._showLoading({
        title: stageLabel(stage),
        message: 'Researching geographic, architectural and document sources.',
        percent,
        stage,
      });
      if (state === 'failed') {
        throw new Error(status?.error || 'Research failed.');
      }
      if (['researched', 'partial'].includes(state) || status?.has_report) {
        let report = null;
        try {
          report = await this.api.getResearch(projectId, { signal: this.state.abort.signal });
        } catch (error) {
          console.warn('[GeoTwin] Research report could not be loaded', error);
        }
        const project = await this.api.getProject(projectId, { signal: this.state.abort.signal });
        if (report) {
          const research = normaliseResearchReport(report);
          project.research = research;
          project.sources = normaliseSources(project.sources, research.sources);
          if (research.confidence !== null) project.confidence = research.confidence;
          project.warnings = uniqueWarnings(project.warnings, research.warnings);
        }
        return project;
      }
      if (Date.now() - startedAt > 15 * 60 * 1000) {
        throw new Error('Research did not finish within 15 minutes.');
      }
      await sleep(delay);
      delay = Math.min(6000, Math.round(delay * 1.4));
    }
  }

  _beginNewWork() {
    this._cancelActiveWork();
    const token = ++this.state.token;
    this.state.abort = new AbortController();
    this.state.startedAt = Date.now();
    return token;
  }

  _cancelActiveWork() {
    this.state.socket?.close?.();
    this.state.socket = null;
    if (this.state.pollTimer) clearTimeout(this.state.pollTimer);
    this.state.pollTimer = null;
    this.state.abort?.abort?.();
    this.state.modelAbort?.abort?.();
    this.state.modelAbort = null;
    this.state.pollDelay = this.config.pollIntervalMs || 2500;
  }

  _prepareForLoading() {
    this.state.modelLoaded = false;
    this.state.loadingKey = null;
    this.state.loadedKey = null;
    this.state.lastPercent = 0;
    this.state.lastJobProgress = 0;
    this.state.startupErrorShown = false;
    this.state.selectedBuildingId = null;
    this.state.selectedFloor = 'all';
    this.state.viewMode = 'exterior';
    this.root.classList.remove('has-model');
    this.root.classList.add('is-loading-model');
    this.$('#empty-state')?.setAttribute('aria-hidden', 'true');
    this.$('#inspector')?.classList.remove('is-active');
    this.buildingPanel.render(null);
    this.floorSelector.render(null);
    this.sourcePanel.renderEmpty();
    this.progressPanel.reset();
    this.viewer?.clearModel({ keepEnvironment: false });
    this.modelControls?.setAvailable(false);
    this._renderExportLinks(null);
    this._setSelectionStatus(null);
    this.hideViewerNotice();
  }

  _applyProject(project, { demo = false } = {}) {
    this.state.project = project;
    this.state.mode = demo ? 'demo' : 'live';
    this.sidebar.renderProject(project, { isDemo: demo });
    this.sourcePanel.render(project);
    const locationName =
      project.location?.displayName || project.location?.name || 'Untitled location';
    const locationEl = this.$('#viewport-location');
    if (locationEl) {
      locationEl.textContent = demo
        ? `${locationName.toUpperCase()} · DEMO`
        : locationName.toUpperCase();
    }
    this.$('#viewport-crs').textContent = 'LOCAL ENU';
    const warningCount = project.warnings?.length ?? 0;
    if (warningCount) {
      this.showViewerNotice(
        `${warningCount} modelling caveat${warningCount === 1 ? '' : 's'} recorded. Review sources and caveats before relying on geometry.`,
        { tone: 'warn' },
      );
    }
  }

  _connectSocket(projectId, token) {
    this.state.socket?.close?.();
    if (!projectId) return;
    const socket = new ProjectSocket({
      projectId,
      apiBaseUrl: this.config.apiBaseUrl,
      wsBaseUrl: this.config.wsBaseUrl,
      onStatus: ({ status, message }) => {
        if (token !== this.state.token) return;
        if (status === 'connected') this._setConnection('connected', 'Live');
        else if (status === 'connecting') this._setConnection('connecting', 'API');
        else if (status === 'reconnecting') this._setConnection('polling', 'Polling');
        else if (status === 'disconnected') this._setConnection('polling', 'Polling');
        else if (status === 'unavailable') this._setConnection('polling', 'Polling');
        else if (status === 'error') this._setConnection('polling', message ? 'Polling' : 'API');
        else if (status === 'closed' && !this.state.modelLoaded) this._setConnection('idle', 'Idle');
      },
      onEvent: (event) => {
        if (token !== this.state.token) return;
        this._handleProgressEvent(event);
      },
    });
    this.state.socket = socket;
    socket.connect();
  }

  async _generateModel(projectId, token) {
    this.progressPanel.update({
      stage: 'research_complete',
      percent: 28,
      message: 'Research complete. Submitting geometry generation.',
    });
    this._showLoading({
      title: 'Starting geometry engine',
      message: 'Dispatching the campus model to the generation worker.',
      percent: 28,
      stage: 'research_complete',
    });
    const job = await this.api.generateModel(projectId, {}, { signal: this.state.abort.signal });
    if (token !== this.state.token) return;
    await this._handleJob(job, token);
  }

  async _handleProgressEvent(event) {
    const projectId = this.state.project?.id;
    if (event.projectId && projectId && event.projectId !== projectId) return;
    this.progressPanel.update({
      stage: event.stage,
      percent: event.percent,
      message: event.message,
      status: event.status,
    });
    this._updateLoadingFromEvent(event);
    this.state.lastPercent = Math.max(this.state.lastPercent, event.percent ?? 0);

    if (event.sources?.length) {
      this.state.project.sources = normaliseSources(
        this.state.project.sources,
        event.sources,
      );
      this.sourcePanel.render(this.state.project);
    }

    if (event.model) {
      await this._handleJob(event.model, this.state.token);
    } else if (event.stage === 'model_ready' && this.state.job && !this.state.modelLoaded) {
      await this._refreshJob(this.state.job.id);
    } else if (event.modelId && !this.state.job) {
      this.state.job = normaliseModelJob({
        model_id: event.modelId,
        project_id: this.state.project.id,
        status: 'running',
        stage: event.stage,
        progress: event.percent,
      });
      this._schedulePoll(this.state.token);
    }

    if (event.stage === 'failed') {
      this._handleJobFailure(event.message || 'Reconstruction failed.');
    }
  }

  _updateLoadingFromEvent(event) {
    if (this.state.modelLoaded) return;
    if (event.stage === 'warning') return;
    this._showLoading({
      title: stageLabel(event.stage),
      message: event.message,
      percent: event.percent,
      stage: event.stage,
    });
  }

  async _handleJob(inputJob, token) {
    if (token !== this.state.token) return;
    let job = inputJob?.raw ? inputJob : normaliseModelJob(inputJob);
    if (!job.id && !job.glbUrl && !job.gltfUrl) return;
    this.state.job = job;
    const stage = inferJobStage(job);
    const percent = Math.max(this.state.lastJobProgress, job.progress || stagePercent(stage, 0));
    this.state.lastJobProgress = percent;
    this.progressPanel.update({
      stage,
      percent,
      message: job.message || stageLabel(stage),
    });
    this._updateJobUi(job);

    const status = normaliseJobStatus(job.status);
    if (status === 'failed' || job.error) {
      this._handleJobFailure(job.error || job.message || 'Model generation failed.');
      return;
    }
    if (isJobReady(job) || job.glbUrl || job.gltfUrl) {
      this._stopPolling();
      await this._loadModel(job, { token });
      return;
    }
    if (status === 'cancelled') {
      this._stopPolling();
      this._handleJobFailure('Model generation was cancelled.');
      return;
    }
    this._schedulePoll(token);
  }

  async _refreshJob(modelId) {
    if (!modelId) return;
    try {
      const job = await this.api.getModel(modelId);
      if (job && this.state.project?.id === (job.projectId || this.state.project?.id)) {
        await this._handleJob(job, this.state.token);
      }
    } catch (error) {
      // Polling continues; the socket may still deliver the ready payload.
      console.warn('[GeoTwin] Job refresh failed', error);
    }
  }

  _schedulePoll(token) {
    if (this.state.pollTimer) clearTimeout(this.state.pollTimer);
    const job = this.state.job;
    if (!job?.id) return;
    const modelId = job.id;
    const projectId = this.state.project?.id;
    const delay = this.state.pollDelay;
    this.state.pollTimer = setTimeout(async () => {
      this.state.pollTimer = null;
      if (token !== this.state.token || this.state.project?.id !== projectId) return;
      try {
        const updated = await this.api.getModel(modelId);
        this.state.pollDelay = this.config.pollIntervalMs || 2500;
        if (token !== this.state.token) return;
        await this._handleJob(updated, token);
      } catch (error) {
        if (token !== this.state.token) return;
        this.state.pollDelay = Math.min(12000, Math.round(this.state.pollDelay * 1.5));
        if (!this.state.startupErrorShown) {
          this.state.startupErrorShown = true;
          this._setConnection('polling', 'Polling');
          this.showToast('Live progress is disconnected. Retrying model status polling.', {
            tone: 'warn',
          });
        }
        this._schedulePoll(token);
      }
    }, delay);
  }

  _stopPolling() {
    if (this.state.pollTimer) clearTimeout(this.state.pollTimer);
    this.state.pollTimer = null;
  }

  _updateJobUi(job) {
    if (!job) return;
    this._renderExportLinks(job);
    if (this.state.modelLoaded) return;
    if (job.glbUrl || job.gltfUrl) {
      this._showLoading({
        title: 'Loading campus twin',
        message: 'Geometry is ready. Streaming the GLB into the viewer.',
        percent: Math.max(88, job.progress || 0),
        stage: 'model_exported',
      });
    }
  }

  async _loadModel(job, { token, metadataOverride = null, geometryOverride = null } = {}) {
    if (token !== this.state.token) return;
    const key = [
      job.id,
      job.glbUrl,
      job.gltfUrl,
      job.metadataUrl,
      job.geometryUrl,
      job.progress,
    ].join('|');
    if (this.state.loadedKey && this.state.loadedKey.startsWith(`${job.id}|`)) return;
    if (this.state.loadingKey?.startsWith(`${job.id}|`)) return;
    this.state.loadingKey = key;
    this.state.modelAbort?.abort?.();
    this.state.modelAbort = new AbortController();
    const signal = this.state.modelAbort.signal;
    const warnings = [...(job.warnings ?? [])];
    let metadata = metadataOverride;
    let geometry = geometryOverride;

    this._showLoading({
      title: 'Loading campus twin',
      message: 'Fetching model metadata and geometry.',
      percent: Math.max(88, job.progress || 0),
      stage: 'model_exported',
    });

    try {
      const baseUrl = this.config.apiBaseUrl;
      const metadataUrl = job.metadataUrl
        ? resolveAssetUrl(job.metadataUrl, { baseUrl })
        : '';
      const geometryUrl = job.geometryUrl
        ? resolveAssetUrl(job.geometryUrl, { baseUrl })
        : '';

      const [metadataResult, geometryResult] = await Promise.allSettled([
        metadata ? Promise.resolve(metadata) : this._fetchJson(metadataUrl, { signal }),
        geometry ? Promise.resolve(geometry) : this._fetchJson(geometryUrl, { signal }),
      ]);
      if (token !== this.state.token) return;
      if (!metadata && metadataResult.status === 'fulfilled') metadata = metadataResult.value;
      if (!geometry && geometryResult.status === 'fulfilled') geometry = geometryResult.value;
      if (!metadata && geometry?.buildings?.some((building) => building?.building_id || building?.footprint_enu)) {
        // Agent 1 publishes the geometry specification but no Agent 2 metadata
        // document; derive viewer labels from the documented spec only.
        metadata = metadataFromGeometrySpec(geometry);
      }
      if (metadataResult.status === 'rejected' && metadataUrl) {
        warnings.push('Model metadata could not be downloaded; floor and building labels may be limited.');
      }
      if (geometryResult.status === 'rejected' && geometryUrl) {
        warnings.push('Geometry metadata could not be downloaded.');
      }
      if (metadata) {
        this._mergeProjectMetadata(metadata);
        this._applyProject(this.state.project, { demo: this.state.mode === 'demo' });
      }

      const fallbackFiles = metadata?.files ?? {};
      const modelUrl = job.glbUrl || job.gltfUrl || fallbackFiles.glb
        ? resolveAssetUrl(
            job.glbUrl || job.gltfUrl || fallbackFiles.glb,
            { baseUrl, documentUrl: metadataUrl || job.metadataUrl },
          )
        : '';
      const environment = this._buildEnvironment(metadata, geometry);

      if (modelUrl) {
        try {
          const result = await this.viewer.loadGLB(modelUrl, {
            metadata,
            environment,
            onProgress: ({ percent }) => {
              if (token !== this.state.token) return;
              const mapped = 90 + Math.round((percent || 0) * 0.08);
              this._showLoading({
                title: 'Streaming geometry',
                message: `Downloading model payload · ${formatPercent(percent)}`,
                percent: mapped,
                stage: 'model_exported',
              });
            },
          });
          if (token !== this.state.token) return;
          this._finishModelLoad({
            metadata,
            geometry,
            job,
            warnings,
            engine: 'GLB',
            result,
            key,
          });
          return;
        } catch (error) {
          warnings.push(`GLB load failed: ${error?.message ?? 'unknown error'}`);
          console.warn('[GeoTwin] GLB load failed, trying footprint fallback.', error);
        }
      }

      // No GLB, or GLB failed: use documented/estimated footprints from research data.
      const fallback = this._buildFallbackDataset(metadata, geometry);
      if (!fallback.buildings.some((building) => building?.footprint)) {
        throw new Error(
          warnings.length
            ? 'The model could not be loaded and no usable footprints were supplied.'
            : 'The model did not provide a GLB or usable building footprints.',
        );
      }
      this._showLoading({
        title: 'Building from footprints',
        message: 'Constructing client-side geometry from the available GeoJSON footprints.',
        percent: 92,
        stage: 'geometry_generating',
      });
      const result = await this.viewer.loadFallback(fallback, { metadata });
      if (token !== this.state.token) return;
      this._finishModelLoad({
        metadata,
        geometry,
        job,
        warnings,
        engine: 'THREE.JS',
        result,
        key,
        fallback: true,
      });
    } catch (error) {
      if (token !== this.state.token) return;
      this._handleModelFailure(error);
    } finally {
      if (this.state.loadingKey === key) this.state.loadingKey = null;
    }
  }

  _finishModelLoad({ metadata, geometry, job, warnings, engine, result, key, fallback = false }) {
    this.state.modelLoaded = true;
    this.state.loadedKey = key;
    this.state.phase = 'ready';
    this.state.selectedBuildingId = null;
    this.state.selectedFloor = 'all';
    this.state.viewMode = 'exterior';
    this.root.classList.add('has-model');
    this.root.classList.remove('is-loading-model');
    this.$('#empty-state')?.setAttribute('aria-hidden', 'true');
    this._hideLoading();
    this.progressPanel.markComplete();
    this._setConnection(this.state.mode === 'demo' ? 'demo' : 'connected', this.state.mode === 'demo' ? 'Demo' : 'Complete');
    this.viewer?.setViewMode('exterior');
    this.viewer?.setFloor('all');
    this.modelControls?.setAvailable(true);
    this.modelControls?.setViewMode('exterior');
    this.modelControls?.updateLayers(this.viewer?.getLayerState() ?? {});
    this.$('#model-engine').textContent = fallback ? 'THREE.JS · GEOJSON' : 'GLB · BLENDER';
    this._renderExportLinks(job, metadata);
    const warningList = uniqueWarnings(this.state.project?.warnings, warnings, result?.warnings, metadata?.warnings);
    if (warningList.length && this.state.project) {
      this.state.project.warnings = warningList;
      this.sourcePanel.render(this.state.project);
    }
    if (fallback) {
      this.showViewerNotice(
        'The GLB was unavailable. This twin was constructed from research footprints; façade and interior details remain estimated where labelled.',
        { tone: 'warn', persist: true },
      );
    } else if (warningList.length) {
      this.showViewerNotice(
        `Model loaded with ${warningList.length} caveat${warningList.length === 1 ? '' : 's'}. Review the source panel.`,
        { tone: 'warn' },
      );
    } else {
      this.hideViewerNotice();
    }
    this.sidebar.renderProject(this.state.project, { isDemo: this.state.mode === 'demo' });
    this.sourcePanel.render(this.state.project);
    this._setSelectionStatus(null);
    const quality = engine === 'GLB' ? 'validated GLB' : 'client geometry';
    this.showToast(`Campus twin ready · ${quality}`, {
      tone: 'success',
      actionLabel: 'Inspect',
      onAction: () => this.$('#building-list')?.querySelector('button')?.click(),
    });
    this._syncControls();
  }

  _handleModelFailure(error) {
    this._hideLoading();
    this.root.classList.remove('is-loading-model');
    if (!this.state.modelLoaded) {
      this.root.classList.remove('has-model');
      this.$('#empty-state')?.removeAttribute('aria-hidden');
    }
    this.progressPanel.update({
      stage: 'failed',
      percent: 0,
      message: error?.message ?? 'Model loading failed.',
    });
    this._setConnection('error', 'Error');
    this.showViewerNotice(
      `${error?.message ?? 'The model could not be loaded.'} You can retry the search or load the demo campus.`,
      { tone: 'error', persist: true },
    );
    this.showToast('The 3D model could not be loaded.', {
      tone: 'error',
      actionLabel: 'Try demo',
      onAction: () => this.loadDemo(),
    });
  }

  _handleStartupError(error) {
    const message =
      error instanceof ApiError
        ? error.message
        : error?.message || 'The reconstruction could not be started.';
    this.search.setBusy(false);
    this._hideLoading();
    this.root.classList.remove('is-loading-model');
    this.$('#empty-state')?.removeAttribute('aria-hidden');
    if (!this.state.project) {
      this.sidebar.reset();
      this.state.phase = 'idle';
    }
    this.progressPanel.update({ stage: 'failed', percent: 0, message });
    this._setConnection(error instanceof ApiError && error.code === 'network_error' ? 'error' : 'polling', 'Offline');
    this.showViewerNotice(message, { tone: 'error', persist: true });
    this.showToast(
      error instanceof ApiError && error.code === 'network_error'
        ? 'Backend unreachable. Start FastAPI on port 8000, or load the demo campus.'
        : message,
      {
        tone: 'error',
        actionLabel: 'Load demo',
        onAction: () => this.loadDemo(),
      },
    );
  }

  _handleJobFailure(message) {
    if (this.state.phase === 'failed') return;
    this.state.phase = 'failed';
    this._hideLoading();
    this.root.classList.remove('is-loading-model');
    if (!this.state.modelLoaded) this.$('#empty-state')?.removeAttribute('aria-hidden');
    this.progressPanel.update({ stage: 'failed', percent: 0, message });
    this._setConnection('error', 'Failed');
    this.showViewerNotice(`Model generation failed: ${message}`, { tone: 'error', persist: true });
    this.showToast('Model generation failed.', {
      tone: 'error',
      actionLabel: 'Try demo',
      onAction: () => this.loadDemo(),
    });
  }

  _buildEnvironment(metadata, geometry) {
    const origin =
      metadata?.coordinate_system?.origin ??
      metadata?.origin ??
      geometry?.origin ??
      this.state.project?.origin ??
      null;
    const included = new Set(metadata?.included_layers ?? []);
    return {
      origin,
      terrain:
        geometry?.terrain ??
        metadata?.terrain ??
        metadata?.environment?.terrain ??
        this.state.project?.terrain ??
        null,
      paths:
        geometry?.paths ??
        metadata?.paths ??
        metadata?.environment?.paths ??
        this.state.project?.paths ??
        [],
      bounds: geometry?.bounds ?? metadata?.bounds ?? null,
      metadata,
      skipTerrain: included.has('terrain'),
      skipPaths: included.has('paths'),
    };
  }

  _buildFallbackDataset(metadata, geometry) {
    const project = this.state.project;
    const rawBuildings = project?.buildings?.map((building) => ({ ...building.raw })) ?? [];
    const buildingKey = (building) => String(building?.id ?? building?.building_id ?? '');
    const geometryById = new Map(
      (geometry?.buildings ?? []).map((building) => [buildingKey(building), building]),
    );
    const metadataById = new Map(
      (metadata?.buildings ?? []).map((building) => [buildingKey(building), building]),
    );
    const merged = rawBuildings.map((building) => {
      const key = buildingKey(building);
      const geo = geometryById.get(key);
      const meta = metadataById.get(key);
      return {
        ...building,
        ...(meta ?? {}),
        ...(geo ?? {}),
        footprint:
          geo?.footprint ??
          geo?.footprint_geojson ??
          meta?.footprint ??
          building.footprint,
        footprint_local:
          geo?.footprint_local ?? localFootprintFromEnu(geo?.footprint_enu) ?? meta?.footprint_local,
        coordinate_system:
          geo?.coordinate_system ??
          (geo?.footprint_enu && !geo?.footprint_geojson ? 'local' : null) ??
          meta?.coordinate_system ??
          building.coordinate_system ??
          'wgs84',
        elevation_m:
          geo?.elevation_m ?? meta?.elevation_m ?? building.elevation_m ?? 0,
        sources: normaliseSources(building.sources ?? [], meta?.sources ?? []),
      };
    });
    if (!merged.length) {
      for (const geo of geometry?.buildings ?? []) {
        const key = buildingKey(geo);
        merged.push({
          ...(metadataById.get(key) ?? {}),
          ...geo,
          id: key,
          footprint: geo.footprint_geojson ?? null,
          footprint_local: localFootprintFromEnu(geo.footprint_enu),
          coordinate_system: geo.footprint_geojson ? 'wgs84' : 'local',
        });
      }
    }
    const origin =
      metadata?.coordinate_system?.origin ??
      geometry?.origin ??
      project?.origin ??
      project?.location ??
      null;
    return {
      buildings: merged,
      origin,
      terrain: geometry?.terrain ?? metadata?.terrain ?? project?.terrain ?? null,
      paths: geometry?.paths ?? metadata?.paths ?? project?.paths ?? [],
      location: project?.location ?? metadata?.location ?? {},
    };
  }

  _mergeProjectMetadata(metadata) {
    if (!metadata || !this.state.project) return;
    const project = this.state.project;
    const metadataBuildings = (metadata.buildings ?? [])
      .map((building, index) => normaliseBuilding(building, index))
      .filter(Boolean);
    if (metadataBuildings.length) {
      const currentById = new Map(project.buildings.map((building) => [building.id, building]));
      const metadataIds = new Set(metadataBuildings.map((building) => building.id));
      const merged = metadataBuildings.map((metaBuilding) => {
        const current = currentById.get(metaBuilding.id);
        if (!current) return metaBuilding;
        return (
          normaliseBuilding({
            ...current.raw,
            ...metaBuilding.raw,
            footprint: metaBuilding.footprint ?? current.footprint,
            sources: [...(current.raw?.sources ?? []), ...(metaBuilding.raw?.sources ?? [])],
          }) ?? metaBuilding
        );
      });
      project.buildings = [
        ...merged,
        ...project.buildings.filter((building) => !metadataIds.has(building.id)),
      ];
    }
    project.sources = normaliseSources(project.sources, metadata.sources ?? []);
    project.warnings = uniqueWarnings(project.warnings, metadata.warnings);
    if (metadata.location) {
      project.location = {
        ...project.location,
        ...normaliseProject({ location: metadata.location, confidence: 0, buildings: [] }).location,
      };
    }
    if (metadata.coordinate_system?.origin) project.origin = metadata.coordinate_system.origin;
    if (metadata.terrain) project.terrain = metadata.terrain;
    if (metadata.paths) project.paths = metadata.paths;
    if (metadata.dataset) project.dataset = metadata.dataset;
    if (Number.isFinite(metadata.confidence)) project.confidence = metadata.confidence;
  }

  _renderExportLinks(job, metadata = null) {
    const container = this.$('#export-links');
    if (!container) return;
    const files = metadata?.files ?? {};
    const baseUrl = this.config.apiBaseUrl;
    const documentUrl = job?.metadataUrl ?? '';
    const entries = [
      ['GLB', job?.glbUrl || files.glb, 'Binary scene'],
      ['glTF', job?.gltfUrl || files.gltf, 'JSON scene'],
      ['Metadata', job?.metadataUrl || files.metadata, 'Provenance'],
      ['Geometry', job?.geometryUrl || files.geometry, 'Footprints'],
    ]
      .map(([label, url, detail]) => {
        if (!url) return null;
        return {
          label,
          detail,
          url: resolveAssetUrl(url, { baseUrl, documentUrl }),
        };
      })
      .filter(Boolean);
    if (!entries.length) {
      container.innerHTML = '<span class="empty-copy">Model exports appear after geometry is generated.</span>';
      return;
    }
    container.innerHTML = `
      <div class="export-grid">
        ${entries
          .map(
            (entry) => `
              <a class="export-link" href="${escapeAttribute(entry.url)}" target="_blank" rel="noreferrer">
                <span class="export-format">${escapeHtml(entry.label)}</span>
                <span class="export-detail">${escapeHtml(entry.detail)}</span>
                <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 3v10M6 9l4 4 4-4M3 15v2h14v-2"/></svg>
              </a>`,
          )
          .join('')}
      </div>`;
  }

  _handleViewerSelection(id, summary) {
    if (!id) {
      this.state.selectedBuildingId = null;
      this.buildingPanel.render(null);
      this.floorSelector.render(null);
      this._setSelectionStatus(null);
      this.sidebar.setSelectedFromViewer(null);
      return;
    }
    this.state.selectedBuildingId = id;
    const building =
      this.state.project?.buildings?.find((entry) => entry.id === id) ??
      this.state.project?.buildings?.find((entry) => String(entry.id) === String(id)) ??
      null;
    this.buildingPanel.render(building, summary);
    this.state.selectedFloor = 'all';
    this.floorSelector.selected = 'all';
    this.floorSelector.render(building);
    this.sidebar.setSelectedFromViewer(id);
    this._setSelectionStatus(building?.name ?? id);
    this.viewer?.setFloor('all');
  }

  _selectFloor(level) {
    this.state.selectedFloor = level;
    this.viewer?.setFloor(level);
    if (level !== 'all' && this.state.viewMode !== 'interior') {
      this.state.viewMode = 'interior';
      this.viewer?.setViewMode('interior');
      this.modelControls?.setViewMode('interior');
      this.modelControls?.updateLayers(this.viewer?.getLayerState() ?? {});
    }
    this._syncControls();
  }

  _setSelectionStatus(name) {
    const el = this.$('#status-selection');
    if (el) el.textContent = name ? `Selected · ${name}` : 'No selection';
  }

  _prepareProjectForMetadataDemo(metadata) {
    const project = projectFromMetadata(metadata, this.config.demoMetadataUrl);
    this.state.project = project;
    this._applyProject(project, { demo: true });
  }

  async loadDemo() {
    if (!this.viewer) {
      this.showToast('The 3D viewer is unavailable in this browser.', { tone: 'error' });
      return;
    }
    const token = this._beginNewWork();
    this.state.mode = 'demo';
    this.search.setValue('Example University, Delhi');
    this.search.setBusy(true);
    this._prepareForLoading();
    this._setConnection('demo', 'Demo');
    this.showToast('Loading the synthetic demonstration campus…', {
      tone: 'info',
      timeout: 3500,
    });
    const metadataUrl = this.config.demoMetadataUrl || DEMO_METADATA;
    try {
      this.progressPanel.update({ stage: 'queued', percent: 3, message: 'Opening demonstration dataset' });
      this._showLoading({
        title: 'Demo reconstruction',
        message: 'Loading a synthetic campus dataset. This is not a survey of a real institution.',
        percent: 3,
        stage: 'queued',
      });
      await sleep(180);
      if (token !== this.state.token) return;
      this.progressPanel.update({ stage: 'location_identified', percent: 14, message: 'Demo location identified' });
      this._showLoading({
        title: 'Demo location',
        message: 'Example University, Delhi · synthetic dataset',
        percent: 14,
        stage: 'location_identified',
      });
      await sleep(220);
      if (token !== this.state.token) return;
      this.progressPanel.update({ stage: 'research_complete', percent: 28, message: 'Sample research loaded' });
      await sleep(180);
      const metadata = await this._fetchJson(metadataUrl, { signal: this.state.abort.signal });
      if (token !== this.state.token) return;
      this._prepareProjectForMetadataDemo(metadata);
      this.progressPanel.update({
        stage: 'buildings_identified',
        percent: 50,
        message: `${metadata.buildings?.length ?? 0} sample buildings identified`,
      });
      this._showLoading({
        title: 'Assembling demo campus',
        message: 'Validating geometry and floor-plan documentation.',
        percent: 50,
        stage: 'buildings_identified',
      });
      const job = demoJobFromMetadata(metadata, this.config.demoMetadataUrl);
      const geometry = await this._fetchJson(
        resolveDocumentFile(this.config.demoMetadataUrl, 'geometry.json'),
        { signal: this.state.abort.signal },
      ).catch(() => null);
      if (token !== this.state.token) return;
      this.progressPanel.update({ stage: 'geometry_generating', percent: 66, message: 'Constructing demo geometry' });
      await this._loadModel(job, {
        token,
        metadataOverride: metadata,
        geometryOverride: geometry,
      });
      if (token === this.state.token) {
        this.state.job = job;
        this.state.modelLoaded = true;
        this._renderExportLinks(job, metadata);
      }
    } catch (error) {
      if (token !== this.state.token) return;
      this._handleStartupError(error);
    } finally {
      if (token === this.state.token) this.search.setBusy(false);
    }
  }

  async _fetchJson(url, { signal } = {}) {
    if (!url) throw new Error('No URL provided.');
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);
    const abortHandler = () => controller.abort();
    signal?.addEventListener?.('abort', abortHandler, { once: true });
    try {
      const response = await fetch(url, { signal: controller.signal, headers: { Accept: 'application/json' } });
      if (!response.ok) {
        throw new Error(`Could not fetch ${url} (HTTP ${response.status}).`);
      }
      return await response.json();
    } catch (error) {
      if (error?.name === 'AbortError') throw new Error('Request timed out.');
      throw error;
    } finally {
      clearTimeout(timeout);
      signal?.removeEventListener?.('abort', abortHandler);
    }
  }

  _showLoading({ title, message, percent, stage }) {
    const overlay = this.$('#loading-overlay');
    if (!overlay) return;
    overlay.hidden = false;
    if (title) this.$('#loading-title').textContent = title;
    if (message) this.$('#loading-message').textContent = message;
    if (typeof percent === 'number' && Number.isFinite(percent)) {
      const clamped = Math.max(0, Math.min(100, Math.round(percent)));
      this.state.lastPercent = clamped;
      const bar = this.$('#loading-bar');
      if (bar) bar.style.width = `${clamped}%`;
      const percentEl = this.$('#loading-percent');
      if (percentEl) percentEl.textContent = formatPercent(clamped);
    }
    if (stage) {
      const stageEl = this.$('#loading-stage');
      if (stageEl) stageEl.textContent = stageLabel(stage).toUpperCase();
    }
  }

  _hideLoading() {
    const overlay = this.$('#loading-overlay');
    if (overlay) overlay.hidden = true;
  }

  showViewerNotice(message, { tone = 'warn', persist = false } = {}) {
    const notice = this.$('#viewer-error');
    if (!notice) return;
    const text = this.$('#viewer-error-message');
    notice.hidden = false;
    notice.dataset.tone = tone;
    notice.classList.toggle('is-persistent', persist);
    if (text) text.textContent = message;
    if (this._noticeTimer) clearTimeout(this._noticeTimer);
    if (!persist) {
      this._noticeTimer = setTimeout(() => this.hideViewerNotice(), 11000);
    }
  }

  hideViewerNotice() {
    const notice = this.$('#viewer-error');
    if (notice) notice.hidden = true;
    if (this._noticeTimer) clearTimeout(this._noticeTimer);
    this._noticeTimer = null;
  }

  showToast(message, { tone = 'info', timeout = 6500, actionLabel = '', onAction = null } = {}) {
    const stack = this.$('#toast-stack');
    if (!stack) return;
    const toast = document.createElement('div');
    toast.className = `toast toast-${tone}`;
    const dot = document.createElement('span');
    dot.className = 'toast-dot';
    const content = document.createElement('span');
    content.className = 'toast-message';
    content.textContent = message;
    toast.append(dot, content);
    if (actionLabel) {
      const action = document.createElement('button');
      action.type = 'button';
      action.className = 'toast-action';
      action.textContent = actionLabel;
      action.addEventListener('click', () => {
        onAction?.();
        toast.remove();
      });
      toast.append(action);
    }
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'toast-close';
    close.setAttribute('aria-label', 'Dismiss notification');
    close.textContent = '×';
    close.addEventListener('click', () => toast.remove());
    toast.append(close);
    stack.append(toast);
    requestAnimationFrame(() => toast.classList.add('is-visible'));
    const timer = setTimeout(() => {
      toast.classList.remove('is-visible');
      setTimeout(() => toast.remove(), 250);
    }, timeout);
    this.toastTimers.add(timer);
    return toast;
  }

  destroy() {
    this._cancelActiveWork();
    this.search?.destroy();
    this.modelControls?.destroy();
    this.viewer?.dispose();
    this.toastTimers.forEach((timer) => clearTimeout(timer));
    document.removeEventListener('keydown', this._onKeydown);
    window.removeEventListener('resize', this._onResize);
    window.removeEventListener('online', this._onOnline);
    window.removeEventListener('offline', this._onOffline);
  }
}

export function createApp(root) {
  return new GeoTwinApp(root);
}
