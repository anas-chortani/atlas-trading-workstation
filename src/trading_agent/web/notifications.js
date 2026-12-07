/* Durable inbox + browser notifications. Delivery is independent of read status. */
(function (global) {
  'use strict';
  const FRESH_MS = 5 * 60 * 1000;
  const CURSOR_PREFIX = 'atlas.notifications.delivered.';
  let options = {}, stream = '', entries = new Map(), summary = {}, before = null;
  let hasOlder = false, oldestInitialized = false, pollTask = null, loadingOlder = false;
  let message = '', lastCatchup = '', memoryCursors = new Map(), explicitOlder = false, listSignature = '';
  const node = id => global.document?.getElementById(id);
  const integer = value => Number.isSafeInteger(Number(value)) && Number(value) >= 0 ? Number(value) : 0;
  const preferences = () => options.preferences?.() || {};
  const element = (tag, className, text) => {
    const item = global.document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = String(text);
    return item;
  };
  function toast(text, error = false) { try { options.toast?.(text, error); } catch (_) {} }
  function unpack(result) { return result?.notifications || result?.inbox || result || {}; }
  function when(timestamp) {
    const date = new Date(Number(timestamp) * 1000);
    return Number.isFinite(date.getTime()) ? date.toISOString().replace('T', ' ').slice(0, 19) + ' UTC' : 'Time unavailable';
  }
  function inboxRecency(item) {
    // Presentation only: unread state and delivery eligibility stay independent.
    const value = item.created_at, seconds = Number(value), milliseconds = seconds * 1000;
    const usable = (typeof value === 'number' || typeof value === 'string') && String(value).trim() !== '' &&
      Number.isFinite(seconds) && seconds > 0 && Number.isFinite(new Date(milliseconds).getTime());
    if (!usable) return {key: 'invalid', fresh: false, label: 'Time unavailable'};
    const age = Date.now() - milliseconds;
    if (age < 0) return {key: 'future', fresh: false, label: 'Timestamp ahead of local clock'};
    return age <= FRESH_MS ? {key: 'recent', fresh: true, label: 'Recent alert · within 5 min'} :
      {key: 'earlier', fresh: false, label: 'Earlier alert'};
  }
  function activate(identity) {
    if (!identity || identity === stream) return;
    stream = String(identity); entries = new Map(); summary = {}; before = null;
    hasOlder = false; oldestInitialized = false; message = ''; lastCatchup = '';
    explicitOlder = false; listSignature = '';
  }
  function readCursor(identity) {
    let stored = 0;
    try { stored = integer(global.localStorage.getItem(CURSOR_PREFIX + identity)); } catch (_) {}
    return Math.max(stored, memoryCursors.get(identity) || 0);
  }
  function writeCursor(identity, value, reset = false) {
    const cursor = reset ? integer(value) : Math.max(readCursor(identity), integer(value));
    memoryCursors.set(identity, cursor);
    try { global.localStorage.setItem(CURSOR_PREFIX + identity, String(cursor)); } catch (_) {}
    return cursor;
  }
  function merge(page, older = false) {
    activate(page.stream_id || page.summary?.stream_id);
    if (page.summary && integer(page.summary.last_id) >= integer(summary.last_id)) summary = page.summary;
    const items = Array.isArray(page.items) ? page.items : [];
    for (const item of items) if (integer(item.id) > 0) entries.set(integer(item.id), item);
    if (older) explicitOlder = true;
    if (!oldestInitialized || older) {
      before = page.next_before_id ?? (items.length ? Math.min(...items.map(item => integer(item.id))) : null);
      hasOlder = !!page.has_more; oldestInitialized = true;
    }
    if (summary.unread === 0) for (const item of entries.values()) item.read = true;
    trimAutomaticInbox();
  }
  function trimAutomaticInbox() {
    if (explicitOlder) return;
    // Delivery still handles every event. The default inbox renders only the
    // latest page; historical rows are fetched explicitly with Load older.
    entries = new Map(Array.from(entries.entries()).sort((a, b) => b[0] - a[0]).slice(0, 50));
    before = entries.size ? Math.min(...entries.keys()) : null;
    hasOlder = integer(summary.total) > entries.size;
  }
  function permissionText() {
    if (!('Notification' in global)) return 'Desktop alerts are unavailable in this browser. Saved alerts still appear here.';
    if (global.Notification.permission === 'denied') return 'Desktop alerts are blocked. Allow this local site in browser settings; your inbox still works.';
    if (global.Notification.permission === 'granted' && preferences().notifications_enabled)
      return 'Desktop alerts enabled. Keep Atlas and this browser page open. Alerts missed while closed stay in this inbox.';
    return 'Enable desktop alerts to see new opportunities outside this page. Browser permission is required.';
  }
  function paint() {
    const badge = node('notification-unread-badge');
    if (badge) {
      badge.textContent = String(integer(summary.unread));
      badge.classList.toggle('hidden', integer(summary.unread) === 0);
    }
    const bell = node('notification-bell');
    if (bell) bell.setAttribute('aria-label', 'Notifications, ' + integer(summary.unread) + ' unread');
    const description = node('notification-inbox-summary');
    if (description) description.textContent = integer(summary.unread) + ' unread · ' + integer(summary.total) + ' saved alerts. ' + (message || permissionText());
    const enable = node('notification-enable-shortcut');
    if (enable) {
      const ready = 'Notification' in global && global.Notification.permission === 'granted' && preferences().notifications_enabled;
      enable.textContent = ready ? 'Desktop alerts enabled' : 'Enable desktop alerts'; enable.disabled = ready;
    }
    const test = node('notification-test');
    if (test) test.disabled = !('Notification' in global) || global.Notification.permission !== 'granted' || !preferences().notifications_enabled;
    const all = node('notification-mark-all');
    if (all) all.disabled = integer(summary.unread) === 0;
    const older = node('notification-load-older');
    if (older) { older.hidden = !hasOlder; older.disabled = loadingOlder; older.textContent = loadingOlder ? 'Loading alerts…' : 'Load older alerts'; }
    const list = node('notification-inbox-list');
    if (!list) return;
    const sorted = Array.from(entries.values()).sort((a, b) => integer(b.id) - integer(a.id));
    const signature = JSON.stringify(sorted.map(item => [item.id, !!item.read, item.kind, item.message, item.created_at, item.opportunity_id, inboxRecency(item).key]));
    if (signature === listSignature) return; // Preserve button focus on unchanged three-second snapshots.
    listSignature = signature;
    const previousScroll = Number.isFinite(list.scrollTop) ? list.scrollTop : 0;
    list.replaceChildren();
    if (!sorted.length) { list.append(element('p', 'notification-empty', 'No alerts yet. Every eligible opportunity Atlas records will appear here automatically.')); list.scrollTop = previousScroll; return; }
    for (const item of sorted) {
      const recency = inboxRecency(item);
      const article = element('article', 'notification-item' + (item.read ? '' : ' unread'));
      const header = element('div', 'notification-item-heading');
      header.append(element('strong', '', item.kind === 'opportunity' ? (recency.fresh ? 'New opportunity' : 'Saved opportunity') : 'Opportunity observation update'),
                    element('span', 'notification-read-state', item.read ? 'Read' : 'Unread'));
      const timing = element('div', 'notification-item-timing');
      timing.append(element('small', '', recency.key === 'invalid' ? 'Time unavailable' : when(item.created_at)),
                    element('span', 'notification-freshness ' + recency.key, recency.label));
      article.append(header, element('p', '', item.message || [item.symbol, item.timeframe, item.side, item.status].filter(Boolean).join(' · ')),
                     timing);
      const actions = element('div', 'notification-item-actions');
      if (item.opportunity_id) {
        const open = element('button', 'button secondary', 'Open opportunity / my trade'); open.type = 'button';
        open.addEventListener('click', () => openOpportunity(item, open)); actions.append(open);
      }
      if (!item.read) {
        const read = element('button', 'text-button', 'Mark read'); read.type = 'button';
        read.addEventListener('click', () => markRead([integer(item.id)], read)); actions.append(read);
      }
      article.append(actions); list.append(article);
    }
    list.scrollTop = previousScroll;
  }
  async function refresh() { try { await options.refresh?.(); } catch (_) {} }
  async function markRead(ids, button) {
    if (button) button.disabled = true;
    try {
      const result = await options.api('/api/notifications/read', { ids });
      const response = unpack(result);
      if (response.summary) summary = response.summary;
      for (const id of ids) if (entries.has(id)) entries.get(id).read = true;
      paint(); await refresh(); return true;
    } catch (error) { toast(error.message || 'Could not mark this notification read.', true); return false; }
    finally { if (button) button.disabled = false; }
  }
  async function openOpportunity(item, button) {
    if (button) button.disabled = true;
    if (!item.read) await markRead([integer(item.id)]);
    try { await options.onOpenOpportunity?.(item.opportunity_id); }
    catch (error) { toast(error.message || 'Could not open this saved opportunity.', true); }
    finally { if (button) button.disabled = false; }
  }
  async function markAllRead() {
    const ceiling = integer(summary.last_id);
    if (!ceiling || !integer(summary.unread)) return;
    const button = node('notification-mark-all'); if (button) button.disabled = true;
    try {
      const response = unpack(await options.api('/api/notifications/read', { through_id: ceiling }));
      if (response.summary) summary = response.summary;
      for (const [id, item] of entries) if (id <= ceiling) item.read = true;
      paint(); await refresh();
    } catch (error) { toast(error.message || 'Could not mark notifications read.', true); }
    finally { paint(); }
  }
  async function loadOlder() {
    if (loadingOlder || !hasOlder || !before) return;
    loadingOlder = true; paint();
    try { merge(unpack(await options.api('/api/notifications/inbox?before=' + before + '&limit=50')), true); }
    catch (error) { toast(error.message || 'Could not load older alerts.', true); }
    finally { loadingOlder = false; paint(); }
  }
  function desktop(item) {
    if (!preferences().notifications_enabled || !('Notification' in global) || global.Notification.permission !== 'granted') return;
    try {
      const title = item.kind === 'opportunity' ? 'Atlas recorded an opportunity' : 'Atlas opportunity observation update';
      const notification = new global.Notification(title, {
        body: (item.message || '') + '\nRecorded ' + when(item.created_at) + '. Open Atlas to review current conditions.',
        tag: 'atlas-' + stream + '-' + integer(item.id)
      });
      notification.onclick = () => { global.focus?.(); openOpportunity(item); notification.close?.(); };
    } catch (_) { message = 'Desktop delivery failed in this browser. The alert is saved in your inbox.'; }
  }
  async function drain() {
    let caughtUp = 0, freshCount = 0, pages = 0, more = false;
    do {
      const requestedStream = stream;
      const page = unpack(await options.api('/api/notifications?after=' + readCursor(stream) + '&limit=200'));
      if (message.startsWith('Notification delivery is reconnecting.')) message = '';
      if (page.stream_id && page.stream_id !== requestedStream) {
        activate(page.stream_id); more = true; pages++; continue;
      }
      if (page.cursor_reset) writeCursor(stream, 0, true);
      const already = readCursor(stream);
      let newestVisible = entries.size ? Math.max(...entries.keys()) : 0;
      const items = (Array.isArray(page.items) ? page.items : []).slice().sort((a, b) => integer(a.id) - integer(b.id));
      if (page.summary) summary = page.summary;
      for (const item of items) {
        const identifier = integer(item.id);
        if (!identifier || identifier <= already) continue;
        // Old delivery backlog is not a request to render its entire history.
        // Keep visible rows fresh and append genuinely new arrivals only.
        if (entries.has(identifier) || identifier > newestVisible) {
          entries.set(identifier, item); newestVisible = Math.max(newestVisible, identifier);
        }
        const age = Date.now() - Number(item.created_at) * 1000;
        if (!item.read && Number.isFinite(age) && age >= -5000 && age <= FRESH_MS) {
          toast((item.message || 'Atlas opportunity update') + ' · recorded ' + when(item.created_at));
          desktop(item); freshCount++;
        } else if (!item.read) caughtUp++;
        writeCursor(stream, identifier);
      }
      writeCursor(stream, integer(page.next_after_id));
      more = !!page.has_more; pages++; trimAutomaticInbox(); paint();
    } while (more && pages < 20);
    if (freshCount) { try { options.playSound?.(); } catch (_) {} }
    if (caughtUp) {
      const key = stream + ':' + readCursor(stream);
      if (lastCatchup !== key) { toast(caughtUp + ' earlier unread alerts are saved in your notification inbox.'); lastCatchup = key; }
    }
    if (more) global.setTimeout?.(() => poll(), 0);
  }
  function poll() {
    if (!options.api || !stream) return Promise.resolve();
    if (pollTask) return pollTask;
    const work = async () => {
      try {
        if (global.navigator?.locks?.request) {
          await global.navigator.locks.request('atlas-notifications-' + stream, { ifAvailable: true }, lock => lock ? drain() : undefined);
        } else await drain(); // Stable tags and shared cursor reduce duplicates without Web Locks.
      } catch (_) { message = 'Notification delivery is reconnecting. Saved alerts remain in the inbox.'; paint(); }
    };
    pollTask = work().finally(() => { pollTask = null; }); return pollTask;
  }
  async function enableDesktop() {
    if (!('Notification' in global)) { toast(permissionText(), true); return; }
    try {
      if (global.Notification.permission === 'denied') { toast(permissionText(), true); return; }
      const permission = global.Notification.permission === 'granted' ? 'granted' : await global.Notification.requestPermission();
      if (permission !== 'granted') { toast('Desktop permission was not granted. Your saved notification inbox still works.', true); paint(); return; }
      await options.savePreferences?.({ notifications_enabled: true }, node('notification-enable-shortcut'), 'Desktop opportunity alerts enabled.');
      message = ''; paint();
    } catch (_) { toast('Desktop alerts could not be enabled in this browser. Your inbox still works.', true); }
  }
  function testDesktop() {
    if (!('Notification' in global) || global.Notification.permission !== 'granted' || !preferences().notifications_enabled) { toast('Enable desktop alerts first.'); return; }
    try {
      new global.Notification('Atlas notification test', { body: 'Desktop alerts are working. This is a test, not a market opportunity.', tag: 'atlas-notification-test' });
      toast('Test notification sent to your browser.');
    } catch (_) { toast('This browser could not display a desktop notification. Your inbox still works.', true); }
  }
  function bind(id, handler) {
    const item = node(id); if (!item || item.dataset.atlasNotificationsBound) return;
    item.dataset.atlasNotificationsBound = 'true'; item.addEventListener('click', handler);
  }
  function init(config) {
    options = config || {};
    bind('notification-enable-shortcut', enableDesktop); bind('notification-test', testDesktop);
    bind('notification-mark-all', markAllRead); bind('notification-load-older', loadOlder);
    bind('notification-bell', () => { options.onOpenInbox?.(); node('notification-inbox')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }); });
    paint();
  }
  function render(state) { if (state?.notifications) merge(state.notifications); paint(); }
  global.AtlasNotifications = { init, render, poll, enableDesktop, testDesktop, markAllRead, loadOlder };
})(window);
