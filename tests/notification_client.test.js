/* Real delivery module exercised without a browser, provider or active database. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../src/trading_agent/web/notifications.js'), 'utf8');
const NOW = 1794300000000;
class Element {
  constructor(tag = 'div') { this.tagName = tag; this.children = []; this.dataset = {}; this.listeners = {}; this.textContent = ''; this.classList = { toggle() {} }; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this[name] = value; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  scrollIntoView() { this.scrolled = true; }
  set innerHTML(_) { throw new Error('Notification text must not use an HTML sink.'); }
}
function makeStorage() {
  const values = new Map();
  return { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value), values };
}
function backend(count, age = 10) {
  const state = { stream: 'workspace-one', events: [], calls: [], readRequests: [], failCall: null, switched: false };
  for (let id = 1; id <= count; id++) state.events.push({ id, kind: 'opportunity', opportunity_id: 'opportunity-' + id,
    message: 'EURUSD BUY fixture ' + id, created_at: NOW / 1000 - (typeof age === 'function' ? age(id) : age), read: false, read_at: null });
  state.summary = () => ({ total: state.events.length, unread: state.events.filter(event => !event.read).length, last_id: state.events.at(-1)?.id || 0 });
  state.page = (items, extra) => ({ ok: true, stream_id: state.stream, summary: state.summary(), items: structuredClone(items), ...extra });
  state.inbox = () => state.page(state.events.slice(-50).reverse(), { has_more: state.events.length > 50,
    next_before_id: state.events.slice(-50)[0]?.id ?? null });
  state.api = async (url, payload) => {
    state.calls.push(url);
    if (state.failCall && state.calls.length === state.failCall) throw new Error('Offline fixture');
    if (url === '/api/notifications/read') {
      state.readRequests.push(structuredClone(payload));
      state.beforeRead?.(payload);
      let marked = 0;
      for (const event of state.events) if (!event.read && (payload.ids?.includes(event.id) || event.id <= payload.through_id)) {
        event.read = true; event.read_at = NOW / 1000; marked++;
      }
      return { ok: true, marked_read: marked, summary: state.summary(), stream_id: state.stream };
    }
    const params = new URL(url, 'http://127.0.0.1').searchParams;
    if (url.startsWith('/api/notifications/inbox')) {
      const before = Number(params.get('before')) || Infinity, limit = Number(params.get('limit')) || 50;
      const items = state.events.filter(event => event.id < before).reverse();
      return state.page(items.slice(0, limit), { has_more: items.length > limit, next_before_id: items.slice(0, limit).at(-1)?.id ?? null });
    }
    state.beforeDelivery?.();
    let after = Number(params.get('after')) || 0;
    const reset = after > state.summary().last_id;
    if (reset) after = 0;
    const limit = Number(params.get('limit')) || 200, items = state.events.filter(event => event.id > after);
    return state.page(items.slice(0, limit), { has_more: items.length > limit, cursor_reset: reset,
      next_after_id: items.slice(0, limit).at(-1)?.id ?? after });
  };
  return state;
}
function client(server, settings = {}) {
  const storage = settings.storage || makeStorage(), toasts = [], desktop = [], dom = new Map(), prefs = { notifications_enabled: true };
  let sounds = 0, permissionRequests = 0, desktopAttempts = 0, opened = null, clockNow = NOW;
  class Notification {
    constructor(title, payload) { desktopAttempts++; if (settings.desktopFails) throw new Error('OS delivery failed fixture'); this.title = title; this.payload = payload; desktop.push(this); }
    static permission = settings.permission || 'granted';
    static async requestPermission() { permissionRequests++; Notification.permission = settings.permissionReply || 'granted'; return Notification.permission; }
    close() { this.closed = true; }
  }
  class ClockDate extends Date { static now() { return clockNow; } }
  const host = { document: { getElementById(id) { if (!dom.has(id)) dom.set(id, new Element()); return dom.get(id); }, createElement: tag => new Element(tag) },
    localStorage: storage, Notification, navigator: settings.locks ? { locks: settings.locks } : {}, focus() {},
    setTimeout: callback => setTimeout(callback, 0) };
  vm.runInNewContext(source, { window: host, Date: ClockDate, console });
  const app = host.AtlasNotifications;
  app.init({ api: server.api, toast: (...args) => toasts.push(args), preferences: () => prefs,
    getState: () => ({ notifications: server.inbox() }), onOpenOpportunity: id => { opened = id; },
    savePreferences: async update => Object.assign(prefs, update), playSound: () => sounds++,
    refresh: async () => app.render({ notifications: server.inbox() }) });
  app.render({ notifications: server.inbox() });
  return { app, desktop, toasts, storage, prefs, dom, host,
    advanceClock(milliseconds) { clockNow += milliseconds; },
    get sounds() { return sounds; }, get permissionRequests() { return permissionRequests; },
    get desktopAttempts() { return desktopAttempts; }, get opened() { return opened; } };
}
function key(stream) { return 'atlas.notifications.delivered.' + stream; }

(async () => {
  const recencyServer = backend(6, id => [10, 900, 10, -1, 10, 900][id - 1]);
  recencyServer.events[2].read = true; recencyServer.events[5].read = true;
  recencyServer.events[4].created_at = 'invalid timestamp fixture';
  const recency = client(recencyServer);
  const rowFor = id => recency.dom.get('notification-inbox-list').children.find(row => row.children[1].textContent === 'EURUSD BUY fixture ' + id);
  const headingFor = id => rowFor(id).children[0].children[0].textContent;
  const recencyFor = id => rowFor(id).children[2].children[1].textContent;
  assert.equal(headingFor(1), 'New opportunity'); assert.equal(headingFor(3), 'New opportunity', 'recent is independent of read status');
  assert.equal(headingFor(2), 'Saved opportunity'); assert.equal(headingFor(6), 'Saved opportunity');
  assert.ok(rowFor(1).className.includes('unread')); assert.ok(rowFor(2).className.includes('unread'), 'an earlier alert can still be unread');
  assert.ok(!rowFor(3).className.includes('unread'));
  assert.equal(recencyFor(2), 'Earlier alert'); assert.equal(recencyFor(6), 'Earlier alert');
  const originalOldTime = new Date(recencyServer.events[1].created_at * 1000).toISOString().replace('T', ' ').slice(0, 19) + ' UTC';
  assert.equal(rowFor(2).children[2].children[0].textContent, originalOldTime, 'catch-up preserves its actual recorded timestamp');
  assert.equal(headingFor(4), 'Saved opportunity'); assert.equal(recencyFor(4), 'Timestamp ahead of local clock', 'future time must not appear fresh');
  assert.equal(headingFor(5), 'Saved opportunity'); assert.equal(recencyFor(5), 'Time unavailable');
  assert.equal(rowFor(5).children[2].children[0].textContent, 'Time unavailable');
  recency.advanceClock(300000); recency.app.render({notifications: recencyServer.inbox()});
  assert.equal(headingFor(1), 'Saved opportunity', 'a formerly recent row ages even when backend fields do not change');
  assert.equal(recencyFor(1), 'Earlier alert');
  assert.equal(recencyServer.calls.length, 0, 'presentation never marks read or performs delivery');
  assert.equal(recency.desktop.length, 0); assert.equal(recency.sounds, 0);
  const boundaryServer = backend(2, id => id === 1 ? 300 : 300.001), boundary = client(boundaryServer);
  assert.equal(boundary.dom.get('notification-inbox-list').children[0].children[0].children[0].textContent, 'Saved opportunity');
  assert.equal(boundary.dom.get('notification-inbox-list').children[1].children[0].children[0].textContent, 'New opportunity');

  const backlog = backend(531, id => id < 530 ? 900 : 10), storage = makeStorage();
  const first = client(backlog, { storage });
  await first.app.poll();
  assert.equal(first.desktop.length, 2, 'old backlog must not generate stale desktop popups');
  assert.equal(first.sounds, 1, 'fresh alerts play at most one sound per delivery batch');
  assert.equal(storage.getItem(key(backlog.stream)), '531');
  assert.equal(backlog.calls.filter(url => url.startsWith('/api/notifications?')).length, 3, '>200 events must paginate');
  assert.equal(first.dom.get('notification-inbox-list').children.length, 50, 'delivery backlog must not create unbounded inbox DOM');
  assert.equal(backlog.summary().unread, 531, 'delivery must not acknowledge reading');
  assert.ok(first.toasts.some(([text]) => text.includes('529 earlier unread')));
  assert.equal(first.permissionRequests, 0, 'permission must never be requested automatically');
  const reloaded = client(backlog, { storage }); await reloaded.app.poll();
  assert.equal(reloaded.desktop.length, 0, 'reload must reuse the persisted delivery cursor');
  assert.equal(reloaded.toasts.length, 0);
  await first.app.loadOlder();
  assert.equal(first.dom.get('notification-inbox-list').children.length, 100, 'older history appears only when explicitly requested');
  const stableRow = first.dom.get('notification-inbox-list').children[0];
  first.dom.get('notification-inbox-list').scrollTop = 87;
  first.app.render({ notifications: backlog.inbox() });
  assert.equal(first.dom.get('notification-inbox-list').children[0], stableRow, 'unchanged snapshots must preserve focused DOM elements');
  assert.equal(first.dom.get('notification-inbox-list').scrollTop, 87);

  const deniedServer = backend(2), denied = client(deniedServer, { permission: 'denied' });
  await denied.app.poll(); await denied.app.enableDesktop();
  assert.equal(denied.desktop.length, 0); assert.equal(denied.permissionRequests, 0);
  assert.equal(denied.storage.getItem(key(deniedServer.stream)), '2');
  assert.equal(denied.dom.get('notification-inbox-list').children.length, 2);

  const permissionServer = backend(1), permission = client(permissionServer, { permission: 'default' });
  permission.prefs.notifications_enabled = false;
  await permission.app.poll(); assert.equal(permission.permissionRequests, 0);
  await permission.app.enableDesktop(); assert.equal(permission.permissionRequests, 1); assert.equal(permission.prefs.notifications_enabled, true);
  permission.app.testDesktop(); assert.equal(permission.desktop[0].title, 'Atlas notification test');
  assert.ok(permission.desktop[0].payload.body.includes('not a market opportunity'));
  assert.equal(permissionServer.events.length, 1, 'test notification must not create a fake opportunity');

  const failingServer = backend(1), failing = client(failingServer, { desktopFails: true });
  await failing.app.poll(); await failing.app.poll();
  assert.equal(failing.desktopAttempts, 1, 'constructor failure must retain inbox and avoid repeated popup attempts');
  assert.equal(failing.storage.getItem(key(failingServer.stream)), '1');
  assert.ok(failing.dom.get('notification-inbox-summary').textContent.includes('Desktop delivery failed'));

  const interruptedServer = backend(450, 900), interrupted = client(interruptedServer);
  interruptedServer.failCall = 2; await interrupted.app.poll();
  assert.equal(interrupted.storage.getItem(key(interruptedServer.stream)), '200', 'network error must checkpoint only handled events');
  interruptedServer.failCall = null; await interrupted.app.poll();
  assert.equal(interrupted.storage.getItem(key(interruptedServer.stream)), '450');
  assert.equal(interrupted.dom.get('notification-inbox-list').children.length, 50);
  assert.ok(!interrupted.dom.get('notification-inbox-summary').textContent.includes('reconnecting'), 'successful recovery clears stale connection warning');

  const largeServer = backend(6000, 900), large = client(largeServer);
  await large.app.poll();
  const deadline = Date.now() + 5000;
  while (large.storage.getItem(key(largeServer.stream)) !== '6000' && Date.now() < deadline)
    await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(large.storage.getItem(key(largeServer.stream)), '6000', '>20 delivery pages must continue after yielding');
  assert.equal(largeServer.summary().unread, 6000);
  assert.equal(large.dom.get('notification-inbox-list').children.length, 50, 'large historical backlogs keep default DOM bounded');

  const lockStorage = makeStorage(), lockedServer = backend(3); let lockHeld = false;
  const locks = { async request(name, options, callback) {
    if (lockHeld) return callback(null);
    lockHeld = true; try { await Promise.resolve(); return await callback({ name }); } finally { lockHeld = false; }
  } };
  const tabA = client(lockedServer, { storage: lockStorage, locks }), tabB = client(lockedServer, { storage: lockStorage, locks });
  await Promise.all([tabA.app.poll(), tabB.app.poll()]); await tabB.app.poll();
  assert.equal(tabA.desktop.length + tabB.desktop.length, 3, 'Web Locks should prevent duplicate delivery across tabs');

  const changedServer = backend(10), changedStorage = makeStorage(); changedStorage.setItem(key(changedServer.stream), '5');
  const changed = client(changedServer, { storage: changedStorage });
  changedServer.beforeDelivery = () => { changedServer.stream = 'workspace-two'; };
  await changed.app.poll();
  assert.equal(changed.desktop.length, 10, 'workspace identity change must refetch from its own cursor, not skip first five');
  assert.equal(changedStorage.getItem(key('workspace-two')), '10');

  const rollbackServer = backend(3), rollbackStorage = makeStorage(); rollbackStorage.setItem(key(rollbackServer.stream), '900');
  const rollback = client(rollbackServer, { storage: rollbackStorage }); await rollback.app.poll();
  assert.equal(rollbackStorage.getItem(key(rollbackServer.stream)), '3');
  assert.equal(rollback.desktop.length, 3, 'restored database with lower IDs must recover rather than silently skip');

  const olderServer = backend(200), older = client(olderServer);
  await older.app.loadOlder(); older.app.render({ notifications: olderServer.inbox() }); await older.app.loadOlder();
  assert.ok(olderServer.calls.includes('/api/notifications/inbox?before=151&limit=50'));
  assert.ok(olderServer.calls.includes('/api/notifications/inbox?before=101&limit=50'), 'snapshot render must preserve older-page position');
  assert.equal(older.dom.get('notification-inbox-list').children.length, 150);

  const ackServer = backend(2), ack = client(ackServer);
  ackServer.beforeRead = () => { if (ackServer.events.length === 2) ackServer.events.push({ id: 3, kind: 'opportunity', opportunity_id: 'late', message: 'Arrived while marking read', created_at: NOW / 1000, read: false }); };
  await ack.app.markAllRead();
  assert.equal(ackServer.readRequests[0].through_id, 2);
  assert.equal(ackServer.summary().unread, 1, 'new arrival beyond frozen mark-all ceiling stays unread');
  assert.equal(ack.dom.get('notification-unread-badge').textContent, '1');

  const unsafeServer = backend(1); unsafeServer.events[0].message = '<img src=x onerror=alert(1)>';
  const safe = client(unsafeServer); await safe.app.poll();
  assert.equal(safe.dom.get('notification-inbox-list').children[0].children[1].textContent, unsafeServer.events[0].message);
  safe.desktop[0].onclick(); await new Promise(resolve => setImmediate(resolve));
  assert.equal(safe.opened, 'opportunity-1', 'desktop click must open the linked saved opportunity');
  console.log('Notification client checks passed: inbox recency/read separation, time validation/aging, backlog, reload, permissions, OS failure, recovery, tabs, workspace change, inbox paging, read ceiling and safe text.');
})().catch(error => { console.error(error); process.exitCode = 1; });
