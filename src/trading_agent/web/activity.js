"use strict";

/* Personal records are user-entered. Atlas's market observations stay separate. */
(() => {
  const LIMIT = 50;
  const labels = {UNDECIDED: 'Not decided', TAKEN: 'Taken', SKIPPED: 'Skipped',
    OPEN: 'Open / no result yet', WIN: 'Win', LOSS: 'Loss', BREAKEVEN: 'Breakeven'};
  const observationLabels = {OPEN: 'Still observing', SUCCESS: 'Target first', FAILURE: 'Stop first',
    AMBIGUOUS: 'Touch order unclear', EXPIRED: 'Window ended'};
  const numericFields = ['entry_price', 'exit_price', 'stop_loss', 'take_profit', 'size', 'fees', 'pnl'];
  let hooks = {}, state = null, page = null, offset = 0, busy = false, signature = '';
  let dialog, form, heading, suggestion, errorBox, saveButton, cancelButton, takenFields, current;
  const records = new Map(), fields = {};

  function node(tag, cls, text) {
    const value = document.createElement(tag);
    if (cls) value.className = cls;
    if (text !== undefined) value.textContent = String(text);
    return value;
  }
  function finite(value) { return value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value)); }
  function number(value) { return finite(value) ? new Intl.NumberFormat(undefined, {maximumFractionDigits: 8}).format(Number(value)) : '—'; }
  function market(symbol) { return typeof symbol === 'string' && symbol.length === 6 ? symbol.slice(0, 3) + ' / ' + symbol.slice(3) : String(symbol || 'Market'); }
  function moment(value) {
    if (!value) return null;
    const date = new Date(typeof value === 'number' ? value * 1000 : value);
    return Number.isFinite(date.getTime()) ? date : null;
  }
  function dateText(value) { const date = moment(value); return date ? date.toISOString().replace('T', ' ').slice(0, 16) + ' UTC' : 'Time unavailable'; }
  function localInput(value) {
    const date = moment(value);
    return date ? new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19) : '';
  }
  function reportError(error) { if (hooks.toast) hooks.toast(error?.message || 'Atlas could not update your journal.', true); }
  function personal(record) { return record.personal_trade || {decision: 'UNDECIDED', outcome: 'OPEN'}; }
  function pill(record) {
    const review = personal(record), decision = review.decision || 'UNDECIDED';
    const outcome = decision === 'TAKEN' ? (review.effective_outcome || review.outcome || 'OPEN') : null;
    const text = labels[decision] + (outcome ? ' · ' + labels[outcome] : '');
    return node('span', 'status-pill ' + (outcome === 'WIN' ? 'buy' : outcome === 'LOSS' ? 'sell' : decision === 'TAKEN' ? 'hold' : 'neutral'), text);
  }
  function originalEntry(record) { return typeof record.entry === 'object' ? record.entry?.price : record.entry; }
  function mergeReview(identifier, review) {
    const record = records.get(String(identifier));
    if (record) records.set(String(identifier), {...record, personal_trade: review});
    if (page) page.opportunities = page.opportunities.map(item => String(item.id) === String(identifier) ? {...item, personal_trade: review} : item);
    signature = '';
  }
  async function afterSave(result) {
    if (result.state && hooks.applyState) hooks.applyState(result.state);
    else if (hooks.refresh) {
      try { await hooks.refresh(true); } catch { /* The POST is already saved; periodic refresh can recover. */ }
    }
    if (state) render(state);
  }
  async function setDecision(record, decision, button) {
    button.disabled = true;
    try {
      const result = await hooks.api('/api/trade-journal/review', {opportunity_id: record.id, decision});
      if (result.review) mergeReview(record.id, result.review);
      await afterSave(result);
      if (hooks.toast) hooks.toast(decision === 'SKIPPED' ? 'Marked as skipped. You can change this later.' : 'Decision saved.');
    } catch (error) { reportError(error); }
    finally { button.disabled = false; }
  }
  function renderSummary(summary) {
    const target = document.getElementById('personal-journal-summary');
    if (!target) return;
    target.replaceChildren();
    [['Opportunities', 'total'], ['To decide', 'undecided'], ['Taken', 'taken'], ['Skipped', 'skipped'],
      ['Your wins', 'win'], ['Your losses', 'loss'], ['Breakeven', 'breakeven'], ['Open / no result', 'open']].forEach(([label, key]) => {
      const item = node('div', 'personal-journal-stat');
      item.append(node('span', '', label), node('strong', '', summary?.[key] ?? 0));
      target.append(item);
    });
  }
  function card(record) {
    const review = personal(record), item = node('article', 'personal-journal-card');
    item.dataset.opportunityId = String(record.id);
    const head = node('div', 'personal-journal-card-heading'), title = node('div');
    title.append(node('h3', '', market(record.symbol) + ' · ' + (record.side || '') + ' · ' + (record.timeframe || '')),
      node('p', '', (record.strategy_label || record.strategy || 'Atlas opportunity') + ' · ' + dateText(record.issued_at || record.created_at)));
    head.append(title, pill(record));
    const levels = node('div', 'personal-journal-levels');
    [['Atlas entry', originalEntry(record)], ['Atlas stop', record.stop_loss], ['Atlas target', record.take_profit]].forEach(([label, value]) => {
      const cell = node('div'); cell.append(node('span', '', label), node('strong', '', number(value))); levels.append(cell);
    });
    const details = node('div', 'personal-journal-record');
    if (review.decision === 'TAKEN') {
      const values = [];
      if (finite(review.entry_price)) values.push('Your entry ' + number(review.entry_price));
      if (finite(review.exit_price)) values.push('Your exit ' + number(review.exit_price));
      if (finite(review.size)) values.push('Size ' + number(review.size) + (review.size_unit ? ' ' + review.size_unit : ''));
      if (values.length) details.append(node('p', '', values.join(' · ')));
      if (finite(review.pnl)) details.append(node('p', 'personal-journal-pnl', 'Your reported P&L: ' + number(review.pnl) + (review.account_currency ? ' ' + review.account_currency : '')));
      if (!values.length && !finite(review.pnl)) details.append(node('p', '', 'Trade details have not been entered yet.'));
    }
    const note = review.notes || review.reason;
    if (note) details.append(node('p', 'personal-journal-note', String(note).slice(0, 280) + (String(note).length > 280 ? '…' : '')));
    const automatic = node('p', 'personal-journal-observation', 'Atlas observation: ' + (observationLabels[record.status] || String(record.status || 'Observing')) + ' · hypothetical levels, not your trade result.');
    const actions = node('div', 'personal-journal-actions');
    const edit = node('button', 'button secondary', review.decision === 'TAKEN' ? 'Edit my trade' : review.decision === 'SKIPPED' ? 'Edit decision / notes' : 'I took this trade');
    edit.type = 'button'; edit.addEventListener('click', () => openReview(record, review.decision === 'UNDECIDED' || !review.decision ? 'TAKEN' : null));
    actions.append(edit);
    if (review.decision !== 'SKIPPED') {
      const skip = node('button', 'text-button', 'I skipped it'); skip.type = 'button';
      skip.addEventListener('click', () => setDecision(record, 'SKIPPED', skip)); actions.append(skip);
    }
    if (review.decision === 'UNDECIDED' || !review.decision) {
      const notes = node('button', 'text-button', 'Notes / decide later'); notes.type = 'button';
      notes.addEventListener('click', () => openReview(record)); actions.append(notes);
    }
    item.append(head, levels, details, automatic, actions);
    return item;
  }
  function drawPage() {
    const target = document.getElementById('personal-journal-list'), pager = document.getElementById('personal-journal-page');
    if (!target || !pager || !page) return;
    renderSummary(page.summary);
    const rows = page.opportunities || [], total = Number(page.total ?? page.summary?.total ?? rows.length);
    const nextSignature = JSON.stringify({offset, total, summary: page.summary, rows: rows.map(row => [row.id, row.status, row.personal_trade])});
    if (nextSignature === signature) return;
    signature = nextSignature;
    target.replaceChildren(); pager.replaceChildren();
    if (!rows.length) target.append(node('p', 'personal-journal-empty', total ? 'No opportunities on this page. Return to the latest page.' : 'Every new saved opportunity will appear here. Mark it taken or skipped, then record your own trade result.'));
    rows.forEach(record => target.append(card(record)));
    const previous = node('button', 'button secondary', 'Newer'), next = node('button', 'button secondary', 'Older');
    previous.type = next.type = 'button'; previous.disabled = offset <= 0 || busy; next.disabled = offset + rows.length >= total || busy;
    previous.addEventListener('click', () => loadPage(Math.max(0, offset - LIMIT)));
    next.addEventListener('click', () => loadPage(offset + LIMIT));
    const range = node('span', '', total ? (offset + 1) + '–' + Math.min(offset + rows.length, total) + ' of ' + total : 'No saved opportunities');
    pager.append(previous, range, next);
  }
  async function loadPage(position) {
    if (busy || !hooks.api) return;
    busy = true; signature = ''; drawPage();
    try {
      const result = await hooks.api('/api/trade-journal?limit=' + LIMIT + '&offset=' + position);
      offset = position; page = result.journal;
      (page.opportunities || []).forEach(record => records.set(String(record.id), record));
    } catch (error) { reportError(error); }
    finally { busy = false; signature = ''; drawPage(); }
  }
  function inputField(name, label, type = 'text', hint = '') {
    const wrapper = node('label', 'personal-journal-field'), control = document.createElement(type === 'textarea' ? 'textarea' : 'input');
    wrapper.append(node('span', '', label));
    control.name = name; control.id = 'personal-trade-' + name;
    if (type !== 'textarea') control.type = type;
    if (type === 'number') { control.step = 'any'; if (name !== 'pnl') control.min = '0'; }
    if (type === 'datetime-local') control.step = '1';
    if (name === 'account_currency') { control.maxLength = 12; control.placeholder = 'For example USD'; }
    if (name === 'size_unit') { control.maxLength = 64; control.placeholder = 'For example lots, ounces or shares'; }
    if (type === 'textarea') { control.rows = name === 'notes' ? 4 : 2; control.maxLength = name === 'notes' ? 6000 : 1200; }
    wrapper.append(control); fields[name] = control;
    if (hint) wrapper.append(node('small', '', hint));
    return wrapper;
  }
  function selectField(name, label, options) {
    const wrapper = node('label', 'personal-journal-field'), control = node('select');
    control.id = 'personal-trade-' + name; control.name = name;
    wrapper.append(node('span', '', label));
    options.forEach(([value, text]) => { const option = node('option', '', text); option.value = value; control.append(option); });
    wrapper.append(control); fields[name] = control;
    return wrapper;
  }
  function decisionChanged() {
    const taken = fields.decision.value === 'TAKEN';
    takenFields.disabled = !taken; takenFields.hidden = !taken;
  }
  function closeEditor() {
    if (saveButton.disabled) return;
    if (typeof dialog.close === 'function') dialog.close(); else dialog.removeAttribute('open');
    current = null;
  }
  function ensureEditor() {
    if (dialog) return;
    dialog = node('dialog', 'personal-trade-dialog'); dialog.setAttribute('aria-labelledby', 'personal-trade-title');
    form = node('form', 'personal-trade-form');
    const head = node('div', 'personal-trade-dialog-heading');
    heading = node('h2', '', 'Record your trade'); heading.id = 'personal-trade-title';
    cancelButton = node('button', 'text-button', 'Close'); cancelButton.type = 'button'; cancelButton.addEventListener('click', closeEditor);
    head.append(heading, cancelButton);
    suggestion = node('p', 'personal-trade-suggestion');
    const intro = node('p', 'personal-journal-help', 'These are your own records. Atlas does not place trades or verify broker results. Its automatic observation stays separate.');
    const decision = selectField('decision', 'Did you take this opportunity?', [['UNDECIDED', 'Not decided yet'], ['TAKEN', 'Yes, I took it'], ['SKIPPED', 'No, I skipped it']]);
    fields.decision.addEventListener('change', decisionChanged);
    takenFields = node('fieldset', 'personal-trade-fields');
    takenFields.append(node('legend', '', 'Your trade details'));
    takenFields.append(selectField('outcome', 'Your result', [['OPEN', 'Open / result not recorded'], ['WIN', 'Win'], ['LOSS', 'Loss'], ['BREAKEVEN', 'Breakeven']]));
    const prices = node('div', 'personal-trade-grid');
    prices.append(inputField('entry_price', 'Your entry price', 'number'), inputField('exit_price', 'Your exit price', 'number'),
      inputField('stop_loss', 'Your stop loss', 'number'), inputField('take_profit', 'Your take profit', 'number'),
      inputField('size', 'Position size', 'number'), inputField('size_unit', 'Size unit'), inputField('fees', 'Fees paid (optional)', 'number'),
      inputField('pnl', 'Your reported P&L (optional)', 'number', 'Enter your statement value; Atlas does not calculate it.'),
      inputField('account_currency', 'Currency of fees / P&L'), inputField('opened_at', 'Opened at (local time)', 'datetime-local'), inputField('closed_at', 'Closed at (local time)', 'datetime-local'));
    takenFields.append(prices);
    const reason = inputField('reason', 'Why did you take it or skip it?', 'textarea');
    const notes = inputField('notes', 'Trade notes', 'textarea', 'Your analysis, actual execution, mistakes, lessons or anything you want to remember.');
    errorBox = node('p', 'personal-trade-error'); errorBox.setAttribute('role', 'alert'); errorBox.hidden = true;
    const footer = node('div', 'personal-trade-dialog-footer');
    saveButton = node('button', 'button primary', 'Save my record'); saveButton.type = 'submit';
    footer.append(node('span', '', 'Changes are saved only when you press Save.'), saveButton);
    form.append(head, suggestion, intro, decision, takenFields, reason, notes, errorBox, footer);
    form.addEventListener('submit', saveEditor);
    dialog.addEventListener('cancel', event => { if (saveButton.disabled) event.preventDefault(); else current = null; });
    dialog.append(form); document.body.append(dialog);
  }
  function openReview(record, preset = null) {
    ensureEditor(); current = record; records.set(String(record.id), record);
    const review = personal(record);
    heading.textContent = market(record.symbol) + ' · Your trade record';
    suggestion.textContent = 'Atlas suggestion: ' + (record.side || '') + ' ' + (record.timeframe || '') + ' · Entry ' + number(originalEntry(record)) + ' · SL ' + number(record.stop_loss) + ' · TP ' + number(record.take_profit) + '. Suggested levels are not your fills.';
    fields.decision.value = preset || review.decision || 'UNDECIDED'; fields.outcome.value = review.outcome || 'OPEN';
    numericFields.forEach(name => { fields[name].value = finite(review[name]) ? String(review[name]) : ''; });
    ['account_currency', 'size_unit', 'reason', 'notes'].forEach(name => { fields[name].value = review[name] || ''; });
    fields.opened_at.value = localInput(review.opened_at); fields.closed_at.value = localInput(review.closed_at);
    errorBox.hidden = true; errorBox.textContent = ''; decisionChanged();
    if (!dialog.open) { if (typeof dialog.showModal === 'function') dialog.showModal(); else dialog.setAttribute('open', ''); }
    fields.decision.focus();
  }
  async function saveEditor(event) {
    event.preventDefault();
    if (!current || saveButton.disabled || !form.reportValidity()) return;
    const payload = {opportunity_id: current.id, decision: fields.decision.value,
      reason: fields.reason.value, notes: fields.notes.value};
    if (payload.decision === 'TAKEN') {
      payload.outcome = fields.outcome.value;
      numericFields.forEach(name => { payload[name] = fields[name].value === '' ? null : Number(fields[name].value); });
      payload.account_currency = fields.account_currency.value.trim().toUpperCase();
      payload.size_unit = fields.size_unit.value.trim();
      for (const name of ['opened_at', 'closed_at']) {
        payload[name] = fields[name].value ? new Date(fields[name].value).getTime() / 1000 : null;
        if (payload[name] !== null && !Number.isFinite(payload[name])) { errorBox.textContent = 'Enter a valid ' + name.replace('_', ' ') + ' time.'; errorBox.hidden = false; return; }
      }
    }
    saveButton.disabled = cancelButton.disabled = true; saveButton.textContent = 'Saving…'; errorBox.hidden = true;
    try {
      const result = await hooks.api('/api/trade-journal/review', payload);
      if (result.review) mergeReview(current.id, result.review);
      await afterSave(result);
      saveButton.disabled = false; closeEditor();
      if (hooks.toast) hooks.toast('Your trade record was saved.');
    } catch (error) { errorBox.textContent = error.message || 'Could not save. Your entered notes are still here.'; errorBox.hidden = false; }
    finally { saveButton.disabled = cancelButton.disabled = false; saveButton.textContent = 'Save my record'; }
  }
  async function showOpportunity(identifier) {
    if (!identifier) return;
    let record = records.get(String(identifier));
    try {
      if (hooks.api) {
        const result = await hooks.api('/api/trade-journal/opportunity?opportunity_id=' + encodeURIComponent(identifier));
        record = result.opportunity; records.set(String(identifier), record);
      }
      if (!record) throw Error('This saved opportunity is not available.');
      openReview(record);
    } catch (error) { reportError(error); }
  }
  function render(nextState) {
    state = nextState;
    const snapshot = state?.trade_journal;
    (state?.tracking?.opportunities || []).forEach(record => records.set(String(record.id), record));
    if (!snapshot) return;
    (snapshot.opportunities || []).forEach(record => records.set(String(record.id), record));
    if (offset === 0 || !page) page = snapshot;
    else page = {...page, summary: snapshot.summary, total: snapshot.total,
      opportunities: page.opportunities.map(record => records.get(String(record.id)) || record)};
    drawPage();
  }
  function init(options) { hooks = {...hooks, ...options}; }
  window.AtlasActivity = {init, render, showOpportunity, openReview, reload: () => loadPage(offset)};
})();
