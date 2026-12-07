/* Offline DOM/API fixtures: these are tests, never visible production opportunities. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const ids = new Map();
class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.events = {}; this.dataset = {}; this.attributes = {}; this.value = ''; this._text = ''; this.disabled = false; this.hidden = false; this.open = false; }
  set id(value) { this._id = value; ids.set(value, this); }
  get id() { return this._id; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  append(...values) { this.children.push(...values); }
  replaceChildren(...values) { this.children = [...values]; this._text = ''; }
  addEventListener(name, callback) { this.events[name] = callback; }
  setAttribute(name, value) { this.attributes[name] = value; if (name === 'open') this.open = true; }
  removeAttribute(name) { delete this.attributes[name]; if (name === 'open') this.open = false; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  focus() { document.activeElement = this; }
  reportValidity() { return true; }
}
const document = {body: new Element('body'), activeElement: null, createElement: tag => new Element(tag), getElementById: id => ids.get(id) || null};
for (const id of ['personal-journal-summary', 'personal-journal-list', 'personal-journal-page']) { const element = new Element('div'); element.id = id; document.body.append(element); }
const sandbox = {window: {}, document, Intl, Date, Number, Map, JSON, String, Error, console};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '..', 'src', 'trading_agent', 'web', 'activity.js'), 'utf8'), sandbox);
const activity = sandbox.window.AtlasActivity;
const record = {id: 'offline-test-opportunity', symbol: 'EURUSD', side: 'BUY', timeframe: 'M15', strategy: 'Offline test fixture',
  entry: 1.1, stop_loss: 1.09, take_profit: 1.12, status: 'OPEN', issued_at: 1700000000,
  personal_trade: {decision: 'UNDECIDED', outcome: 'OPEN', effective_outcome: null, notes: '<img src=x onerror="bad()">'}};
let state = {trade_journal: {opportunities: [record], summary: {total: 51, undecided: 51, taken: 0, skipped: 0, win: 0, loss: 0, open: 0, breakeven: 0}, total: 51, limit: 50, offset: 0}};
const requests = [], notices = [];
let rejectSave = false;
activity.init({
  api: async (url, payload) => {
    requests.push({url, payload});
    if (payload) {
      if (rejectSave) throw new Error('Offline validation rejection');
      const review = {...record.personal_trade, ...payload};
      review.effective_outcome = review.decision === 'TAKEN' ? review.outcome : null;
      record.personal_trade = review;
      state = {...state, trade_journal: {...state.trade_journal, opportunities: [{...record}], summary: {...state.trade_journal.summary, taken: review.decision === 'TAKEN' ? 1 : 0}}};
      return {review, state};
    }
    if (url.startsWith('/api/trade-journal/opportunity?')) return {opportunity: {...record}};
    if (url.includes('offset=50')) return {journal: {...state.trade_journal, opportunities: [{...record, id: 'older-test-record'}], offset: 50}};
    throw new Error('Unexpected offline request: ' + url);
  },
  applyState: value => activity.render(value),
  toast: (message, error) => notices.push({message, error})
});
const walk = node => [node, ...node.children.flatMap(walk)];
const byTag = (node, tag) => walk(node).filter(item => item.tagName === tag.toUpperCase());
const byText = (node, text) => walk(node).find(item => item.tagName === 'BUTTON' && item.textContent === text);
const field = name => ids.get('personal-trade-' + name);

async function run() {
  activity.render(state);
  assert.equal(requests.length, 0, 'Polling an already supplied journal must not trigger another request.');
  const list = ids.get('personal-journal-list');
  assert.equal(byTag(list, 'img').length, 0, 'Saved notes must be literal text, never HTML.');
  assert.ok(list.textContent.includes('<img src=x onerror="bad()">'));

  activity.openReview(record, 'TAKEN');
  const dialog = byTag(document.body, 'dialog')[0], form = byTag(dialog, 'form')[0];
  assert.equal(dialog.open, true);
  assert.equal(field('entry_price').value, '', 'Atlas suggestion must never be inserted as an actual fill.');
  assert.equal(field('stop_loss').value, '');
  assert.equal(field('notes').maxLength, 6000);
  assert.equal(field('reason').maxLength, 1200);
  field('entry_price').value = '1.1003'; field('notes').value = 'Typed but not yet saved';
  activity.render({...state, trade_journal: {...state.trade_journal, opportunities: [{...record, status: 'SUCCESS'}]}});
  assert.equal(field('entry_price').value, '1.1003', 'Three-second updates must preserve unsaved fields.');
  assert.equal(field('notes').value, 'Typed but not yet saved');
  assert.equal(dialog.open, true);

  field('outcome').value = 'WIN'; field('pnl').value = '19.25'; field('account_currency').value = 'usd';
  field('size').value = '0.1'; field('size_unit').value = 'lots';
  field('opened_at').value = '2026-11-10T10:00:00'; field('closed_at').value = '2026-11-10T10:30:00';
  await form.events.submit({preventDefault() {}});
  let saved = requests.at(-1).payload;
  assert.equal(saved.decision, 'TAKEN'); assert.equal(saved.outcome, 'WIN'); assert.equal(saved.entry_price, 1.1003);
  assert.equal(saved.pnl, 19.25); assert.equal(saved.account_currency, 'USD'); assert.equal(saved.size_unit, 'lots');
  assert.equal(saved.stop_loss, null); assert.equal(saved.exit_price, null, 'Empty actual fields stay null.');
  assert.equal(saved.opened_at, new Date('2026-11-10T10:00:00').getTime() / 1000);
  assert.equal(dialog.open, false); assert.equal(record.personal_trade.outcome, 'WIN');

  // A decision-only change must preserve the previously written outcome/details.
  const skip = byText(ids.get('personal-journal-list'), 'I skipped it');
  assert.ok(skip);
  await skip.events.click();
  saved = requests.at(-1).payload;
  assert.equal(saved.decision, 'SKIPPED'); assert.equal('outcome' in saved, false);
  assert.equal(record.personal_trade.outcome, 'WIN'); assert.equal(record.personal_trade.effective_outcome, null);

  await activity.showOpportunity('offline-test-opportunity');
  assert.ok(requests.at(-1).url.includes('opportunity_id=offline-test-opportunity'));
  assert.equal(dialog.open, true, 'Notification links must open the specific saved opportunity.');
  field('notes').value = 'Keep my rejected notes'; field('decision').value = 'TAKEN';
  rejectSave = true;
  await form.events.submit({preventDefault() {}});
  assert.equal(dialog.open, true); assert.equal(field('notes').value, 'Keep my rejected notes');
  const error = byTag(dialog, 'p').find(item => item.attributes.role === 'alert');
  assert.equal(error.hidden, false); assert.equal(error.textContent, 'Offline validation rejection');
  assert.equal(byText(dialog, 'Save my record').disabled, false);

  const next = byText(ids.get('personal-journal-page'), 'Older');
  assert.equal(next.disabled, false);
  await next.events.click();
  assert.ok(requests.at(-1).url.endsWith('limit=50&offset=50'));
  assert.ok(ids.get('personal-journal-page').textContent.includes('51–51 of 51'));
  assert.equal(field('notes').value, 'Keep my rejected notes', 'Pagination must not disturb an open editor.');
  console.log('Activity UI checks passed: safe rendering, unsaved edits, explicit fills, saves, decision changes, deep links, errors and pagination.');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
