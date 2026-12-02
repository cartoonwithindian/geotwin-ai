import { describe, expect, it, vi } from 'vitest';
import { ProjectSocket } from '../src/websocket.js';

class FakeSocket {
  static instances = [];

  constructor(url) {
    this.url = url;
    this.closed = null;
    FakeSocket.instances.push(this);
  }

  close(code, reason) {
    this.closed = { code, reason };
  }
}

describe('ProjectSocket', () => {
  it('subscribes, ignores heartbeats, and emits normalised progress', () => {
    FakeSocket.instances = [];
    const events = [];
    const statuses = [];
    const socket = new ProjectSocket({
      projectId: 'project 1',
      url: 'ws://example.test/ws/projects/project%201',
      WebSocketImpl: FakeSocket,
      onEvent: (event) => events.push(event),
      onStatus: (status) => statuses.push(status),
      logger: { warn: () => {} },
    });
    socket.connect();
    const connection = FakeSocket.instances[0];
    expect(connection.url).toBe('ws://example.test/ws/projects/project%201');
    connection.onopen();
    connection.onmessage({ data: JSON.stringify({ type: 'heartbeat' }) });
    connection.onmessage({ data: JSON.stringify({ type: 'progress', data: { stage: 'model_ready', percent: 0.8 } }) });
    connection.onmessage({ data: 'not-json' });
    expect(events).toHaveLength(1);
    expect(events[0].stage).toBe('model_ready');
    expect(events[0].percent).toBe(80);
    expect(statuses.some((entry) => entry.status === 'connected')).toBe(true);
  });

  it('reconnects with exponential backoff and eventually reports unavailable', () => {
    FakeSocket.instances = [];
    const timers = [];
    const statuses = [];
    const socket = new ProjectSocket({
      projectId: 'p1',
      url: 'ws://example.test/ws/projects/p1',
      WebSocketImpl: FakeSocket,
      maxRetries: 2,
      baseDelayMs: 100,
      setTimeoutImpl: (callback, delay) => {
        timers.push({ callback, delay });
        return timers.length;
      },
      clearTimeoutImpl: () => {},
      onStatus: (status) => statuses.push(status.status),
      logger: { warn: () => {} },
    });
    socket.connect();
    FakeSocket.instances[0].onclose({ code: 1006 });
    expect(timers[0].delay).toBe(100);
    timers[0].callback();
    FakeSocket.instances[1].onclose({ code: 1006 });
    expect(timers[1].delay).toBe(200);
    timers[1].callback();
    FakeSocket.instances[2].onclose({ code: 1006 });
    expect(statuses).toContain('unavailable');
    expect(timers).toHaveLength(2);
  });

  it('does not reconnect after an intentional close', () => {
    FakeSocket.instances = [];
    const setTimeoutImpl = vi.fn();
    const socket = new ProjectSocket({
      projectId: 'p1',
      url: 'ws://example.test/ws/projects/p1',
      WebSocketImpl: FakeSocket,
      setTimeoutImpl,
      logger: { warn: () => {} },
    });
    socket.connect();
    FakeSocket.instances[0].onopen();
    socket.close();
    FakeSocket.instances[0].onclose({ code: 1006 });
    expect(setTimeoutImpl).not.toHaveBeenCalled();
    expect(FakeSocket.instances[0].closed.code).toBe(1000);
  });

  it('reports unavailable when no WebSocket implementation exists', () => {
    const statuses = [];
    const socket = new ProjectSocket({
      projectId: 'p1',
      WebSocketImpl: null,
      onStatus: (status) => statuses.push(status),
      logger: { warn: () => {} },
    });
    socket.connect();
    expect(statuses.at(-1).status).toBe('unavailable');
  });
});
