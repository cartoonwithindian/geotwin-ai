import { normaliseProgressEvent } from './lib/contracts.js';
import { websocketUrl } from './lib/urls.js';

/**
 * Resilient WebSocket wrapper for project progress.
 * The app polls the job endpoint as a fallback; this socket is an enhancement.
 */
export class ProjectSocket {
  constructor({
    projectId,
    url = null,
    apiBaseUrl,
    wsBaseUrl,
    WebSocketImpl = globalThis.WebSocket,
    setTimeoutImpl = globalThis.setTimeout?.bind(globalThis),
    clearTimeoutImpl = globalThis.clearTimeout?.bind(globalThis),
    location = globalThis.location,
    maxRetries = 8,
    baseDelayMs = 800,
    maxDelayMs = 15000,
    onEvent = () => {},
    onStatus = () => {},
    logger = console,
  } = {}) {
    this.projectId = projectId;
    this.url =
      url ??
      websocketUrl(projectId, {
        apiBaseUrl,
        wsBaseUrl,
        location,
      });
    this.WebSocketImpl = WebSocketImpl;
    this.setTimeoutImpl = setTimeoutImpl;
    this.clearTimeoutImpl = clearTimeoutImpl;
    this.maxRetries = maxRetries;
    this.baseDelayMs = baseDelayMs;
    this.maxDelayMs = maxDelayMs;
    this.onEvent = onEvent;
    this.onStatus = onStatus;
    this.logger = logger;
    this.socket = null;
    this.retries = 0;
    this.closedByUser = false;
    this.connected = false;
    this.reconnectTimer = null;
    this.status = 'idle';
  }

  connect() {
    if (!this.WebSocketImpl || !this.projectId) {
      this.#setStatus('unavailable', 'WebSocket is not available');
      return this;
    }
    this.closedByUser = false;
    this.#clearReconnect();
    this.#open();
    return this;
  }

  #open() {
    this.#setStatus(this.retries ? 'reconnecting' : 'connecting');
    let socket;
    try {
      socket = new this.WebSocketImpl(this.url);
    } catch (error) {
      this.logger?.warn?.('[GeoTwin] WebSocket create failed', error);
      this.#scheduleReconnect();
      return;
    }
    this.socket = socket;
    socket.onopen = () => {
      this.connected = true;
      this.retries = 0;
      this.#setStatus('connected');
    };
    socket.onmessage = (event) => {
      this.#handleMessage(event?.data);
    };
    socket.onerror = () => {
      this.#setStatus('error', 'Progress stream interrupted');
    };
    socket.onclose = (event) => {
      this.connected = false;
      this.socket = null;
      if (this.closedByUser || event?.code === 1000) {
        this.#setStatus('closed');
        return;
      }
      this.#setStatus('disconnected', 'Progress stream disconnected');
      this.#scheduleReconnect();
    };
  }

  #handleMessage(data) {
    if (typeof data !== 'string') {
      this.logger?.warn?.('[GeoTwin] Ignoring non-text WebSocket event');
      return;
    }
    let payload;
    try {
      payload = JSON.parse(data);
    } catch {
      this.logger?.warn?.('[GeoTwin] Ignoring malformed progress event');
      return;
    }
    if (payload?.type === 'heartbeat' || payload?.type === 'pong') return;
    const event = normaliseProgressEvent(payload, this.projectId);
    if (event) this.onEvent(event);
  }

  #scheduleReconnect() {
    if (this.closedByUser) return;
    if (this.retries >= this.maxRetries) {
      this.#setStatus('unavailable', 'Progress stream unavailable; polling model status');
      return;
    }
    const delay = Math.min(this.maxDelayMs, this.baseDelayMs * 2 ** this.retries);
    this.retries += 1;
    this.#setStatus('reconnecting', `Reconnecting in ${Math.round(delay / 1000)}s`);
    this.#clearReconnect();
    this.reconnectTimer = this.setTimeoutImpl(() => {
      this.reconnectTimer = null;
      if (!this.closedByUser) this.#open();
    }, delay);
  }

  #clearReconnect() {
    if (this.reconnectTimer !== null) {
      this.clearTimeoutImpl?.(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  #setStatus(status, message = '') {
    this.status = status;
    this.onStatus({ status, message, attempt: this.retries });
  }

  close() {
    this.closedByUser = true;
    this.#clearReconnect();
    try {
      this.socket?.close(1000, 'client closed');
    } catch {
      // no-op
    }
    this.socket = null;
    this.connected = false;
    this.#setStatus('closed');
  }
}
