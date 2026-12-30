/* Review free-text model inputs before attaching them to a new run. */
let assumptionDraft;
let assumptionRequest;
const assumptionPercent = new Intl.NumberFormat('en-US', {style: 'percent', maximumFractionDigits: 4});
const assumptionMoney = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});
const assumptionLabels = {
  revenue_growth: 'Revenue growth', operating_margin: 'Operating margin', cash_tax_rate: 'Cash tax rate',
  depreciation_and_amortization_to_sales: 'D&A / revenue', capex_to_sales: 'Capex / revenue',
  operating_nwc_to_sales: 'Operating NWC / revenue', wacc: 'WACC', terminal_growth: 'Terminal growth',
  dcf: 'Unlevered DCF', ev_revenue: 'EV / revenue', ev_ebitda: 'EV / EBITDA',
  market_comparables: 'P/E comparables', pro_forma: 'Capitalized earnings'
};
const driverFields = Object.keys(assumptionLabels).slice(0, 8);
el('driver-name').replaceChildren(...driverFields.map(key => new Option(assumptionLabels[key], key)));

function assumptionMessage(role, text) {
  const thread = el('assumption-chat-log');
  const message = document.createElement('article');
  message.className = role === 'You' ? 'chat-message reader' : 'chat-message';
  const label = document.createElement('strong');
  label.textContent = role;
  const body = document.createElement('p');
  body.textContent = text;
  message.append(label, body);
  thread.append(message);
  thread.hidden = false;
  thread.scrollTop = thread.scrollHeight;
}

function assumptionSettings(draft) {
  const settings = [];
  const forecast = draft.forecast_overrides;
  if (forecast.years != null) settings.push('Forecast horizon · ' + forecast.years + ' years');
  for (const [scenario, rates] of Object.entries(forecast.scenarios || {})) {
    const label = scenario[0].toUpperCase() + scenario.slice(1);
    for (const [driver, value] of Object.entries(rates)) {
      settings.push(label + ' · ' + assumptionLabels[driver] + ' · ' + assumptionPercent.format(Number(value)));
    }
  }
  for (const [method, entry] of Object.entries(draft.valuation_weights)) {
    settings.push(assumptionLabels[method] + ' · ' + entry.weight_pct + '% weight · ' + entry.rationale);
  }
  if (!Object.keys(forecast).length) settings.push('The next run will use its provisional SEC-backed forecast where available.');
  if (!Object.keys(draft.valuation_weights).length) settings.push('Methodology weights are pending.');
  const list = el('assumption-settings');
  list.replaceChildren(...settings.map(text => {
    const item = document.createElement('li');
    item.textContent = text;
    return item;
  }));
  el('assumption-warning').textContent = draft.warning || '';
  el('assumption-warning').hidden = !draft.warning;
  el('assumption-preview').hidden = false;
  const panel = el('assumption-valuation');
  const preview = draft.valuation_preview;
  panel.replaceChildren();
  panel.hidden = !preview;
  if (preview) {
    const header = document.createElement('strong');
    header.textContent = preview.ticker
      ? 'Valuation preview · ' + preview.ticker + ' · ' + preview.as_of.slice(0, 10)
      : 'Valuation preview';
    const rows = document.createElement('ul');
    const lines = [];
    if (preview.blocker) lines.push(preview.blocker);
    if (preview.forecast_blocker) lines.push(preview.forecast_blocker);
    for (const [scenario, result] of Object.entries(preview.dcf || {})) {
      lines.push(scenario[0].toUpperCase() + scenario.slice(1) + ' DCF · ' +
        (result.implied_price == null ? result.blocker : assumptionMoney.format(result.implied_price)));
    }
    for (const [scenario, rates] of Object.entries(preview.scenario_rates || {})) {
      const caseLabel = scenario[0].toUpperCase() + scenario.slice(1);
      const drivers = Object.entries(rates).map(([key, value]) =>
        assumptionLabels[key] + ' ' + assumptionPercent.format(Number(value)));
      if (drivers.length) lines.push(caseLabel + ' · ' + drivers.join(' · '));
    }
    if (preview.weighted_indication != null) {
      lines.push('Weighted indication · ' + assumptionMoney.format(preview.weighted_indication));
    }
    for (const [method, reason] of Object.entries(preview.method_blockers || {})) {
      lines.push(assumptionLabels[method] + ' · ' + reason);
    }
    for (const line of lines) {
      const row = document.createElement('li');
      row.textContent = line;
      rows.append(row);
    }
    panel.append(header, rows);
    if (preview.forecast?.base?.length) {
      const forecast = document.createElement('details');
      const title = document.createElement('summary');
      title.textContent = 'Base forecast and DCF sensitivity';
      const data = document.createElement('ul');
      for (const year of preview.forecast.base) {
        const row = document.createElement('li');
        row.textContent = 'Year ' + year.year + ' · Revenue ' + assumptionMoney.format(year.revenue) +
          ' · EBIT ' + assumptionMoney.format(year.operating_income) +
          ' · Unlevered FCF ' + assumptionMoney.format(year.unlevered_free_cash_flow);
        data.append(row);
      }
      for (const cell of preview.sensitivity || []) {
        const row = document.createElement('li');
        row.textContent = 'WACC ' + assumptionPercent.format(cell.wacc) +
          ' / terminal growth ' + assumptionPercent.format(cell.terminal_growth) + ' · ' +
          (cell.implied_price == null ? cell.blocker : assumptionMoney.format(cell.implied_price));
        data.append(row);
      }
      forecast.append(title, data);
      panel.append(forecast);
    }
  }
}

function clearAssumptionChat() {
  assumptionRequest?.abort();
  assumptionRequest = undefined;
  assumptionDraft = undefined;
  el('assumption-chat-log').replaceChildren();
  el('assumption-chat-log').hidden = true;
  el('assumption-preview').hidden = true;
  el('assumption-clear').hidden = true;
  el('assumption-send').disabled = false;
  el('driver-apply').disabled = false;
  el('driver-value').value = '';
  el('assumption-message').readOnly = false;
  el('assumption-message').value = '';
  el('assumption-status').textContent = '';
}

function assumptionDraftForRun() {
  if (assumptionRequest || el('assumption-message').value.trim() || el('driver-value').value.trim()) {
    throw new Error('Apply or clear your pending assumption edits before running research.');
  }
  if (assumptionDraft?.warning) throw new Error(assumptionDraft.warning);
  if (assumptionDraft?.valuation_preview?.invalid_edits) throw new Error(assumptionDraft.valuation_preview.blocker);
  return assumptionDraft?.id;
}

async function updateAssumptions(direct = false) {
  const field = el('assumption-message');
  const message = field.value.trim();
  const rate = el('driver-value').value.trim();
  const scope = el('driver-case').value;
  const driver = el('driver-name').value;
  if (assumptionRequest || (direct ? !rate : !message)) return;
  if (direct && (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(rate) || el('mode').value !== 'annual')) {
    el('assumption-status').textContent = 'Enter a decimal percentage and choose annual reporting.';
    return;
  }
  const ticker = el('target').value.trim().toUpperCase();
  if (!ticker) {
    el('assumption-status').textContent = 'Enter a ticker before editing research assumptions.';
    el('target').focus();
    return;
  }
  const request = new AbortController();
  assumptionRequest = request;
  el('assumption-clear').hidden = false;
  el('assumption-send').disabled = true;
  el('driver-apply').disabled = true;
  field.readOnly = true;
  el('assumption-status').textContent = direct ? 'Recalculating…' : 'Interpreting your instructions…';
  try {
    const data = await jsonRequest('/api/assumptions', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, signal: request.signal,
      body: JSON.stringify({ticker, previous: assumptionDraft?.id, report_id: chatReport,
        ...(direct ? {forecast_edits: {scenarios: {[scope]: {[driver]: rate + 'e-2'}}}} : {message})})
    });
    if (assumptionRequest !== request) return;
    assumptionDraft = data;
    assumptionMessage('You', direct ? scope + ' · ' + assumptionLabels[driver] + ' · ' + rate + '%' : message);
    assumptionMessage('Desk', data.reply || 'Review the settings below.');
    assumptionSettings(data);
    if (direct) el('driver-value').value = '';
    else field.value = '';
    el('assumption-status').textContent = '';
  } catch (error) {
    if (assumptionRequest === request) el('assumption-status').textContent = error.message;
  } finally {
    if (assumptionRequest === request) {
      assumptionRequest = undefined;
      field.readOnly = false;
      el('assumption-send').disabled = false;
      el('driver-apply').disabled = false;
      (direct ? el('driver-value') : field).focus();
    }
  }
}

el('assumption-send').addEventListener('click', () => updateAssumptions());
el('driver-apply').addEventListener('click', () => updateAssumptions(true));
el('assumption-clear').addEventListener('click', clearAssumptionChat);
el('target').addEventListener('input', () => {
  const ticker = el('target').value.trim().toUpperCase();
  if (!assumptionRequest && (!assumptionDraft || assumptionDraft.ticker === ticker)) return;
  clearAssumptionChat();
  el('assumption-status').textContent = 'Ticker changed. Start a new assumptions draft for this ticker.';
});
el('assumption-message').addEventListener('keydown', event => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    updateAssumptions();
  }
});
