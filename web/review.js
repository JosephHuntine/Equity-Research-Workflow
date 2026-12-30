/* Analyst workspace for the currently open saved report. */
let review;
let evidenceLimit = 20;
const reviewFields = {
  approved_on: 'analyst-date', rating: 'analyst-rating', target_price_usd: 'analyst-target',
  analyst_name: 'analyst-name', analyst_email: 'analyst-email', produced_on: 'analyst-produced-on',
  horizon_months: 'analyst-horizon', company_overview: 'analyst-overview',
  risks: 'analyst-risks',
  investment_analysis: 'analyst-investment-analysis', risk_analysis: 'analyst-risk-analysis',
  industry_description: 'analyst-industry-description',
  market_analysis: 'analyst-market-analysis',
  assumptions_rationale: 'analyst-assumptions', valuation_rationale: 'analyst-valuation'
};
const reviewNumber = new Intl.NumberFormat('en-US', {maximumFractionDigits: 4});
const reviewMoney = new Intl.NumberFormat('en-US', {style:'currency', currency:'USD'});
const reviewPercent = new Intl.NumberFormat('en-US', {style:'percent', maximumFractionDigits: 2});

function reviewNode(tag, text = '', className = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

function reviewLink(text, url) {
  const node = reviewNode('span', text);
  if (!url) return node;
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:' || parsed.username || parsed.password) return node;
    const link = reviewNode('a', text);
    link.href = parsed.href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
  } catch {
    return node;
  }
}

function reviewTable(caption, columns, rows) {
  const container = reviewNode('div', '', 'review-table');
  container.tabIndex = 0;
  container.setAttribute('role', 'region');
  container.setAttribute('aria-label', caption);
  const table = reviewNode('table');
  const header = table.createTHead().insertRow();
  for (const label of columns) {
    const cell = reviewNode('th', label);
    cell.scope = 'col';
    header.append(cell);
  }
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const value of row) {
      const cell = tr.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value ?? '—';
    }
  }
  container.append(table);
  return container;
}

function renderReviewFinancials(facts) {
  const items = [];
  const periods = facts.period_keys || ['current', 'prior'];
  for (const [metric, observations] of Object.entries(facts.concepts || {})) {
    for (const period of periods) {
      const row = observations[period];
      if (!row) continue;
      items.push([metric.replaceAll('_', ' '), period.replaceAll('_', ' '), row.start || 'Instant',
        row.end, reviewNumber.format(row.val), row.unit, reviewLink(row.accn, row.filing_url)]);
    }
  }
  const container = el('review-financials');
  if (!items.length) {
    container.replaceChildren(reviewNode('p', 'This packet has no saved financial statement observations.', 'muted small'));
    return;
  }
  container.replaceChildren(
    reviewNode('p', 'Reported Fact · ' + (facts.mode || 'annual') + ' filing observations', 'muted small'),
    reviewTable('Reported financials', ['Metric', 'Period', 'Start', 'End', 'Value', 'Unit', 'SEC accession'], items)
  );
}

function renderReviewForecast(packet) {
  const container = el('review-forecast');
  container.replaceChildren();
  const model = packet.forecasts?.operating_forecast;
  const assumptions = packet.assumptions?.operating_model?.scenarios || {};
  const notes = packet.assumptions?.basis || 'Saved forecast model';
  if (!model) {
    container.append(reviewNode('p', packet.blockers?.operating_forecast || 'Operating forecast unavailable.', 'muted small'));
    return;
  }
  const cases = ['bear', 'base', 'bull'];
  const displayCase = name => name[0].toUpperCase() + name.slice(1);
  const assumptionKeys = ['revenue_growth', 'operating_margin', 'cash_tax_rate', 'capex_to_sales', 'wacc', 'terminal_growth'];
  const assumptionRows = cases.filter(key => assumptions[key]).map(key => [
    displayCase(key), ...assumptionKeys.map(field =>
      assumptions[key][field] == null ? '—' : reviewPercent.format(Number(assumptions[key][field])))
  ]);
  const estimateRows = cases.flatMap(key => (model.scenarios[key] || []).map(row => [
    displayCase(key), row.year, ...['revenue','operating_income','capex','unlevered_free_cash_flow']
      .map(field => row[field] == null ? '—' : reviewNumber.format(row[field]))
  ]));
  container.append(
    reviewNode('p', 'Analyst Assumption · ' + notes, 'muted small'),
    reviewTable('Operating assumptions', ['Case','Revenue growth','EBIT margin','Tax rate','Capex / sales','WACC','Terminal growth'], assumptionRows),
    reviewNode('p', 'Analyst Estimate · forecast amounts in USD', 'muted small'),
    reviewTable('Forecast amounts', ['Case','Year','Revenue','EBIT','Capex','Unlevered FCF'], estimateRows)
  );
  for (const line of model.limitations || []) container.append(reviewNode('p', line, 'muted small'));
  const linked = packet.forecasts?.linked_statements;
  if (!linked) return;
  if (linked.blocker) {
    container.append(reviewNode('p', 'Linked statements unavailable. ' + linked.blocker, 'muted small'));
    return;
  }
  const opening = linked.opening_balance;
  container.append(reviewNode('p',
    'Opening balance · ' + opening.period_end + ' · SEC accession ' + opening.accession, 'muted small'));
  const linkedRows = cases.flatMap(key => linked.scenarios[key].rows.map(row => [
    displayCase(key), row.year,
    ...[row.income_statement.net_income, row.cash_flow.operating_cash_flow, row.balance_sheet.cash,
      row.balance_sheet.assets, row.balance_sheet.liabilities, row.balance_sheet.equity,
      row.debt_schedule.ending_debt].map(value => reviewNumber.format(value))
  ]));
  if (linkedRows.length) container.append(reviewTable('Linked statements in USD',
    ['Case', 'Year', 'Net income', 'Operating cash flow', 'Cash', 'Assets', 'Liabilities', 'Equity', 'Debt'], linkedRows));
  for (const key of cases) {
    const scenario = linked.scenarios[key];
    if (scenario.blocker) {
      const gap = scenario.funding_gap == null ? '' : ' Funding gap USD ' + reviewNumber.format(scenario.funding_gap) + '.';
      container.append(reviewNode('p', displayCase(key) + ' year ' + scenario.blocked_year +
        '. ' + scenario.blocker + gap, 'muted small'));
    }
  }
}

function renderReviewEvidence() {
  const all = review?.data?.packet.evidence || [];
  const selected = el('evidence-filter').value;
  const claims = selected ? all.filter(item => item.status === selected) : all;
  el('evidence-count').textContent = claims.length
    ? 'Showing ' + Math.min(evidenceLimit, claims.length) + ' of ' + claims.length + ' claims'
    : 'No claims match this view.';
  el('evidence-more').hidden = claims.length <= evidenceLimit;
  const result = document.createDocumentFragment();
  for (const claim of claims.slice(0, evidenceLimit)) {
    const item = reviewNode('details', '', 'review-entry small');
    item.append(reviewNode('summary', claim.status + ' · ' + claim.text));
    item.append(reviewNode('p', [claim.claim_type, claim.claim_id].filter(Boolean).join(' · '), 'muted'));
    if (claim.review_note) item.append(reviewNode('p', claim.review_note));
    if (claim.calculation?.expression) item.append(reviewNode('p', claim.calculation.expression));
    if (claim.calculation?.unit && claim.calculation?.value != null) {
      item.append(reviewNode('p', claim.calculation.value + ' ' + claim.calculation.unit));
    }
    const sources = reviewNode('ul');
    for (const source of claim.evidence || []) {
      const description = [source.filing || source.source_id || source.source || source.tag, source.source_date,
        source.period_end ? 'period ended ' + source.period_end : null, source.artifact, source.field]
        .filter(Boolean).join(' · ');
      const li = reviewNode('li');
      li.append(reviewLink(description || 'Source record', source.source_urls?.[0] || source.source_url));
      if (source.value != null && source.unit) li.append(reviewNode('p', source.value + ' ' + source.unit));
      if (source.claim_ids?.length) li.append(reviewNode('p', 'Related claims: ' + source.claim_ids.join(', '), 'muted'));
      if (source.quote) li.append(reviewNode('p', source.quote, 'muted'));
      if (source.excerpt_matches === false) li.append(reviewNode('p', 'Excerpt differs from the saved source.'));
      if (source.excerpt_matches === null) li.append(reviewNode('p', 'Saved source record unavailable.'));
      sources.append(li);
    }
    if (sources.childElementCount) item.append(sources);
    result.append(item);
  }
  el('review-evidence').replaceChildren(result);
}

function reviewFeedback(error = '', status = '') {
  el('review-error').textContent = error;
  el('review-error').hidden = !error;
  el('review-status').textContent = status;
}

function reviewActionFeedback(error = '', status = '') {
  el('review-action-error').textContent = error;
  el('review-action-error').hidden = !error;
  el('review-action-status').textContent = status;
  el('review-action-status').hidden = !status;
}

function clearReviewPreview() {
  const link = el('open-review-preview');
  if (link.hasAttribute('href')) URL.revokeObjectURL(link.href);
  link.removeAttribute('href');
  el('review-preview-link').hidden = true;
}

function bindAnalystReview(id, summary) {
  if (review?.id === id) return;
  review = {id, available: summary.research_packet_available};
  clearReviewPreview();
  el('review-workspace').hidden = true;
  el('review-title').textContent = summary.ticker + ' · Analyst review';
  el('review-context').textContent = summary.research_packet_available
    ? 'Saved research packet' : 'This saved run has no research packet.';
  el('review-reload').hidden = !summary.research_packet_available;
  reviewFeedback();
  reviewActionFeedback();
  if (!el('review-panel').hidden) openAnalystReview();
}

function renderReviewPublications(state) {
  const list = el('review-publication-list');
  list.replaceChildren();
  el('review-publications').hidden = !state.data.published.length;
  for (const item of state.data.published) {
    const li = reviewNode('li');
    const link = reviewNode('a', 'Open published report · ' + item.approved_on + ' · ' +
      item.rating + ' · ' + reviewMoney.format(item.target_price_usd));
    link.href = '/api/published/' + state.id + '/' + item.revision;
    link.target = '_blank';
    link.rel = 'noopener';
    li.append(link);
    list.append(li);
  }
}

function renderCallQuotes(state) {
  const saved = state.data.decision?.earnings_call_quotes || [];
  const fields = [
    ['quote', 'Exact quote', 400, 'textarea'],
    ['transcript_excerpt', 'Transcript excerpt with surrounding context', 1400, 'textarea'],
    ['speaker', 'Speaker and title', 100, 'text'],
    ['call_date', 'Call date (YYYY-MM-DD)', 10, 'text'],
    ['source_url', 'Transcript URL (HTTPS)', 500, 'text'],
    ['locator', 'Timestamp, page, or section', 150, 'text'],
    ['interpretation', 'Analyst interpretation', 450, 'textarea'],
    ['valuation_effect', 'Effect on forecast or valuation', 350, 'textarea']
  ];
  el('review-call-quotes').replaceChildren();
  el('review-call-details').open = saved.length > 0;
  state.callQuotes = Array.from({length: 2}, (_, index) => {
    const group = reviewNode('div', '', 'review-entry');
    group.append(reviewNode('strong', `Quote ${index + 1}`));
    const inputs = {};
    for (const [key, title, limit, type] of fields) {
      const label = reviewNode('label', title, 'field');
      const input = reviewNode(type === 'textarea' ? 'textarea' : 'input');
      if (type === 'textarea') input.rows = 2;
      input.maxLength = limit;
      input.value = saved[index]?.[key] || '';
      inputs[key] = input;
      label.append(input);
      group.append(label);
    }
    el('review-call-quotes').append(group);
    return inputs;
  });
}

function renderReviewForm(state) {
  const {packet, decision, blockers, review_error: reviewError} = state.data;
  const queue = packet.analyst_guardrails.publication_review.review_queue;
  const items = queue?.items || [];
  state.controls = new Map();
  el('review-findings').replaceChildren();
  el('analyst-peer-commentary').replaceChildren();
  state.peerCommentary = Object.fromEntries((packet.analyst_guardrails.publication_review.peer_selection?.selected || []).map(ticker => {
    const label = reviewNode('label', ticker + ' business overlap', 'field');
    const field = reviewNode('textarea');
    field.rows = 2;
    field.maxLength = 220;
    field.disabled = !!reviewError;
    field.value = decision?.peer_commentary?.[ticker] || '';
    label.append(field);
    el('analyst-peer-commentary').append(label);
    return [ticker, field];
  }));
  for (const item of items) {
    const article = reviewNode('article', '', 'review-entry');
    article.append(reviewNode('strong', item.severity === 'blocker' ? 'Blocking finding' : 'Analyst review finding'));
    article.append(reviewNode('p', item.message));
    if (item.artifacts?.length) article.append(reviewNode('p', item.artifacts.join(' · '), 'muted small'));
    if (Object.keys(item.details || {}).length) {
      const details = reviewNode('details', '', 'small');
      details.append(reviewNode('summary', 'Finding details'), reviewNode('pre', JSON.stringify(item.details, null, 2)));
      article.append(details);
    }
    const disposition = decision?.dispositions?.[item.id];
    const statusLabel = reviewNode('label', 'Disposition', 'field');
    const select = reviewNode('select');
    for (const [value, label] of Object.entries({
      open: 'Open', accepted_with_rationale: 'Accepted with rationale', resolved: 'Resolved'
    })) select.add(new Option(label, value));
    select.value = disposition?.status || 'open';
    statusLabel.append(select);
    const reasonLabel = reviewNode('label', 'Rationale', 'field');
    const rationale = reviewNode('textarea');
    rationale.rows = 2;
    rationale.maxLength = 1400;
    rationale.value = disposition?.rationale || '';
    reasonLabel.append(rationale);
    article.append(statusLabel, reasonLabel);
    state.controls.set(item.id, {select, rationale});
    el('review-findings').append(article);
  }
  if (!items.length) el('review-findings').append(reviewNode('p',
    queue ? 'No automated review queue findings.' : 'This run predates the Analyst Guardrails review queue.', 'muted small'));
  el('review-blockers').replaceChildren(...blockers.map(reason => reviewNode('li', reason)));
  el('review-blocked').hidden = !blockers.length;
  for (const [key, id] of Object.entries(reviewFields)) {
    const value = decision?.[key];
    el(id).value = Array.isArray(value) ? value.join('\n') : value ?? '';
  }
  el('analyst-date').min = packet.company_profile.as_of.slice(0, 10);
  el('analyst-produced-on').min = el('analyst-date').value || el('analyst-date').min;
  el('analyst-approved').checked = false;
  for (const id of Object.values(reviewFields)) el(id).disabled = !!reviewError;
  for (const {select, rationale} of state.controls.values()) select.disabled = rationale.disabled = !!reviewError;
  renderThesisTracking(state);
  renderCallQuotes(state);
  renderReviewPublications(state);
  refreshReviewButtons(state);
}

function refreshReviewButtons(state) {
  const canEdit = !!state?.data?.decision && !state.loading && !state.saving;
  el('analyst-save').disabled = !canEdit;
  el('analyst-preview').disabled = !canEdit;
  el('analyst-approved').disabled = !canEdit || !!state?.data?.blockers.length;
  el('analyst-publish').disabled = el('analyst-approved').disabled || !el('analyst-approved').checked;
  el('review-reload').disabled = !!(state?.loading || state?.saving);
  el('review-tracking').disabled = !canEdit;
  el('review-call-quotes').disabled = !canEdit;
}

async function openAnalystReview(reload = false) {
  const state = review;
  if (!state?.available || state.loading || state.saving || (state.data && !reload)) return;
  state.loading = true;
  refreshReviewButtons(state);
  reviewFeedback('', 'Loading saved review…');
  try {
    const data = await jsonRequest('/api/review/' + state.id);
    if (review !== state) return;
    state.data = data;
    clearReviewPreview();
    const profile = data.packet.company_profile;
    el('review-context').textContent = [profile.name, 'Run as of ' + profile.as_of.slice(0, 10)].filter(Boolean).join(' · ');
    renderReviewFinancials(data.packet.historical_financials);
    renderReviewForecast(data.packet);
    const statuses = [...new Set((data.packet.evidence || []).map(item => item.status))].sort();
    el('evidence-filter').replaceChildren(new Option('All claims', ''),
      ...statuses.map(status => new Option(status.replaceAll('_', ' '), status)));
    evidenceLimit = 20;
    renderReviewEvidence();
    renderReviewForm(state);
    el('review-workspace').hidden = false;
    reviewFeedback(data.review_error);
    reviewActionFeedback();
  } catch (error) {
    if (review === state) reviewFeedback(error.message);
  } finally {
    state.loading = false;
    if (review === state) refreshReviewButtons(state);
  }
}

el('review-reload').addEventListener('click', () => openAnalystReview(true));
el('evidence-filter').addEventListener('change', () => {
  evidenceLimit = 20;
  renderReviewEvidence();
});
el('evidence-more').addEventListener('click', () => {
  evidenceLimit += 20;
  renderReviewEvidence();
});
el('analyst-form').addEventListener('input', event => {
  if (event.target === el('analyst-date')) {
    el('analyst-produced-on').min = event.target.value || event.target.min;
  }
  if (event.target !== el('analyst-approved')) {
    el('analyst-approved').checked = false;
    clearReviewPreview();
  }
  refreshReviewButtons(review);
});
el('analyst-form').addEventListener('invalid', event => {
  reviewActionFeedback(event.target.validationMessage);
}, true);
el('analyst-form').addEventListener('submit', async event => {
  event.preventDefault();
  const state = review;
  if (!state?.data?.decision || state.saving || state.loading) return;
  const action = event.submitter?.value || 'save';
  if (action === 'publish' && el('analyst-publish').disabled) return;
  for (const field of event.currentTarget.elements) {
    if (field.validity?.badInput) {
      reviewActionFeedback(field.validationMessage);
      field.focus();
      return;
    }
  }
  const decision = {...state.data.decision, approved: action === 'publish'};
  for (const [key, id] of Object.entries(reviewFields)) {
    const value = el(id).value.trim();
    decision[key] = key === 'risks' ? value.split(/\r?\n/).map(line => line.trim()).filter(Boolean)
      : key === 'horizon_months' ? (value ? Number(value) : null) : value;
  }
  Object.assign(decision, readThesisTracking(state));
  decision.peer_commentary = Object.fromEntries(Object.entries(state.peerCommentary).map(([ticker, field]) =>
    [ticker, field.value.trim()]).filter(([, value]) => value));
  decision.earnings_call_quotes = state.callQuotes.map(inputs =>
    Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value.trim()]))
  ).filter(row => Object.values(row).some(Boolean));
  decision.dispositions = Object.fromEntries([...state.controls].map(([id, entry]) => [
    id, {status: entry.select.value, rationale: entry.rationale.value.trim()}
  ]));
  state.saving = true;
  refreshReviewButtons(state);
  reviewActionFeedback('', {
    publish: 'Rendering the approved report…', save: 'Saving the review draft…', preview: 'Rendering the draft preview…'
  }[action]);
  try {
    const response = await jsonRequest('/api/review/' + state.id, {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({action, revision: state.data.revision, decision})
    });
    if (review !== state) return;
    if (action === 'save') {
      state.data.revision = response.revision;
      state.data.decision = decision;
      reviewActionFeedback('', 'Review draft saved in this run.');
    } else if (action === 'preview') {
      clearReviewPreview();
      el('open-review-preview').href = URL.createObjectURL(new Blob([response.preview_html], {type: 'text/html;charset=utf-8'}));
      el('review-preview-link').hidden = false;
      reviewActionFeedback('', 'Draft preview ready.');
    } else {
      const item = {...response, revision: response.publication};
      state.data.published = [item, ...state.data.published.filter(row => row.revision !== item.revision)];
      renderReviewPublications(state);
      el('analyst-approved').checked = false;
      reviewActionFeedback('', 'Approved report is ready to open under Published research.');
    }
  } catch (error) {
    if (review === state) reviewActionFeedback(error.message);
  } finally {
    state.saving = false;
    if (review === state) refreshReviewButtons(state);
  }
});
