/* Analyst-authored thesis tests and catalysts. The signed decision owns both. */
function trackingField(parent, label, value = '', options = {}) {
  const wrapper = reviewNode('label', label, 'field');
  const field = reviewNode(options.choices ? 'select' : options.rows ? 'textarea' : 'input');
  if (options.choices) {
    field.add(new Option('Choose ' + label.toLowerCase(), ''));
    for (const [key, title] of options.choices) field.add(new Option(title, key));
  } else if (options.rows) {
    field.rows = options.rows;
  } else if (options.type) {
    field.type = options.type;
    if (options.type === 'number') field.step = 'any';
  }
  if (options.limit) field.maxLength = options.limit;
  field.value = value;
  wrapper.append(field);
  parent.append(wrapper);
  return field;
}

function trackingChanged(state) {
  el('analyst-approved').checked = false;
  refreshReviewButtons(state);
}

function setCatalystChoices(state) {
  const theses = state.thesisTracking.theses.filter(card => card.fields);
  for (const card of state.thesisTracking.catalysts) {
    if (!card.fields) continue;
    const select = card.fields.thesis_id;
    const previous = select.value || card.thesisId;
    select.replaceChildren(new Option('Choose thesis', ''),
      ...theses.map(thesis => new Option(thesis.fields.title.value || 'Untitled thesis', thesis.id)));
    select.value = theses.some(thesis => thesis.id === previous) ? previous : '';
    card.thesisId = '';
  }
}

function refreshTrackingLimits(state) {
  for (const [group, button] of [['theses', 'add-thesis'], ['catalysts', 'add-catalyst']]) {
    el(button).disabled = state.thesisTracking[group].length >= state.data.tracking_options.limit;
  }
}

function attachTrackingCard(state, group, card, article, label) {
  const actions = reviewNode('div', '', 'review-controls');
  const remove = reviewNode('button', 'Remove ' + label, 'secondary small');
  remove.type = 'button';
  remove.addEventListener('click', () => {
    state.thesisTracking[group] = state.thesisTracking[group].filter(item => item !== card);
    article.remove();
    setCatalystChoices(state);
    refreshTrackingLimits(state);
    trackingChanged(state);
    el(group === 'theses' ? 'add-thesis' : 'add-catalyst').focus();
  });
  actions.append(remove);
  article.append(actions);
  state.thesisTracking[group].push(card);
  el(group === 'theses' ? 'tracked-theses' : 'tracked-catalysts').append(article);
}

function evidenceControls(state, article, card) {
  const options = state.data.tracking_options.evidence;
  const field = trackingField(article, 'Packet evidence', '', {
    choices: options.map(item => [item.id, item.id + ' · ' + item.text.slice(0, 120)])
  });
  const add = reviewNode('button', 'Link evidence', 'secondary small');
  add.type = 'button';
  add.disabled = true;
  const selected = reviewNode('ul', '', 'tracking-link-list small');
  article.append(add, selected);
  const byId = new Map(options.map(item => [item.id, item]));
  function renderLinks() {
    selected.replaceChildren();
    for (const id of card.evidenceIds) {
      const evidence = byId.get(id);
      const li = reviewNode('li');
      li.append(reviewNode('span', id + ' · ' + (evidence?.text || 'Evidence unavailable')));
      const remove = reviewNode('button', 'Unlink', 'secondary small');
      remove.type = 'button';
      remove.setAttribute('aria-label', 'Unlink evidence ' + id);
      remove.addEventListener('click', () => {
        card.evidenceIds.delete(id);
        renderLinks();
        trackingChanged(state);
        field.focus();
      });
      li.append(remove);
      selected.append(li);
    }
    field.disabled = !options.length;
    add.disabled = !field.value || card.evidenceIds.has(field.value);
  }
  field.addEventListener('change', () => { add.disabled = !field.value || card.evidenceIds.has(field.value); });
  add.addEventListener('click', () => {
    if (field.value) card.evidenceIds.add(field.value);
    field.value = '';
    renderLinks();
    trackingChanged(state);
    field.focus();
  });
  renderLinks();
}

function newThesis(state, data = {}) {
  const article = reviewNode('details', '', 'review-entry tracking-entry');
  article.open = !data.id;
  const title = reviewNode('summary', data.title || (typeof data === 'string' ? 'Saved thesis narrative' : 'New thesis'));
  article.append(title);
  if (typeof data === 'string') {
    const field = trackingField(article, 'Saved thesis narrative', data, {rows: 3, limit: 1400});
    attachTrackingCard(state, 'theses', {legacy: field}, article, 'thesis');
    return;
  }
  const opts = state.data.tracking_options;
  const outcome = data.expected_outcome || {};
  const fields = {
    title: trackingField(article, 'Thesis title', data.title, {limit: 120}),
    statement: trackingField(article, 'Thesis statement', data.statement, {rows: 2, limit: 1400}),
    financial_implication: trackingField(article, 'Financial implication', data.financial_implication, {rows: 2, limit: 500})
  };
  const layout = reviewNode('div', '', 'review-fields');
  article.append(layout);
  fields.status = trackingField(layout, 'Thesis status', data.status || 'Unchanged',
    {choices: opts.statuses.map(status => [status, status])});
  const outcomeFields = {
    metric: trackingField(layout, 'Outcome metric', outcome.metric, {choices: Object.entries(opts.metrics)
      .map(([key, metric]) => [key, metric.label + ' (' + metric.unit + ')'])}),
    operator: trackingField(layout, 'Comparison', outcome.operator, {choices: Object.entries(opts.operators)}),
    target: trackingField(layout, 'Threshold', outcome.target, {type: 'number'}),
    period_kind: trackingField(layout, 'Reporting period', outcome.period_kind, {choices: opts.periods
      .map(period => [period, period[0].toUpperCase() + period.slice(1)])}),
    period_end: trackingField(layout, 'Period end', outcome.period_end, {type: 'date'})
  };
  const hint = reviewNode('p', 'Enter amounts in full dollars and rates as percentages, such as 18 for 18%.', 'muted small tracking-help');
  article.append(hint);
  const card = {id: data.id || crypto.randomUUID(), fields, outcomeFields, evidenceIds: new Set(data.evidence_ids || [])};
  evidenceControls(state, article, card);
  fields.title.addEventListener('input', () => {
    title.textContent = fields.title.value || 'Untitled thesis';
    setCatalystChoices(state);
  });
  attachTrackingCard(state, 'theses', card, article, 'thesis');
  setCatalystChoices(state);
  if (!data.id) fields.title.focus();
}

function newCatalyst(state, data = {}) {
  const article = reviewNode('details', '', 'review-entry tracking-entry');
  article.open = !data.id;
  const title = reviewNode('summary', data.event || (typeof data === 'string' ? 'Saved catalyst narrative' : 'New catalyst'));
  article.append(title);
  if (typeof data === 'string') {
    const field = trackingField(article, 'Saved catalyst narrative', data, {rows: 3, limit: 1400});
    attachTrackingCard(state, 'catalysts', {legacy: field}, article, 'catalyst');
    return;
  }
  const fields = {
    event: trackingField(article, 'Catalyst event', data.event, {limit: 240}),
    expected_date: trackingField(article, 'Estimated date (optional)', data.expected_date, {type: 'date'}),
    expected_effect: trackingField(article, 'Expected effect', data.expected_effect, {rows: 2, limit: 500}),
    thesis_id: trackingField(article, 'Related thesis', '', {choices: []})
  };
  fields.event.addEventListener('input', () => { title.textContent = fields.event.value || 'Untitled catalyst'; });
  const card = {id: data.id || crypto.randomUUID(), fields, thesisId: data.thesis_id || ''};
  attachTrackingCard(state, 'catalysts', card, article, 'catalyst');
  setCatalystChoices(state);
  if (!data.id) fields.event.focus();
}

function renderThesisTracking(state) {
  state.thesisTracking = {theses: [], catalysts: []};
  el('tracked-theses').replaceChildren();
  el('tracked-catalysts').replaceChildren();
  for (const row of state.data.decision?.investment_thesis || []) newThesis(state, row);
  for (const row of state.data.decision?.catalysts || []) newCatalyst(state, row);
  refreshTrackingLimits(state);
}

function readThesisTracking(state) {
  const values = fields => Object.fromEntries(Object.entries(fields).map(([key, field]) => [key, field.value.trim()]));
  return {
    investment_thesis: state.thesisTracking.theses.map(card => card.legacy ? card.legacy.value.trim() : {
      id: card.id, ...values(card.fields), expected_outcome: values(card.outcomeFields), evidence_ids: [...card.evidenceIds]
    }),
    catalysts: state.thesisTracking.catalysts.map(card => card.legacy ? card.legacy.value.trim() : {
      id: card.id, ...values(card.fields)
    })
  };
}

el('add-thesis').addEventListener('click', () => {
  if (!review?.data?.decision) return;
  newThesis(review);
  refreshTrackingLimits(review);
  trackingChanged(review);
});
el('add-catalyst').addEventListener('click', () => {
  if (!review?.data?.decision) return;
  newCatalyst(review);
  refreshTrackingLimits(review);
  trackingChanged(review);
});
