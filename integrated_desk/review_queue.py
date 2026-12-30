"""Deterministic Analyst Guardrails findings from the artifacts of one run."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from .research_packet import CLAIM_REVIEW_VERSION, ClaimStatus, load_object, narrative_claims
from .worksheet import render as render_worksheet
from .model_reconciliation import failures
from .valuation import annual_fact


FACTS = 'team/facts.json'
COMPANYFACTS = 'team/companyfacts_raw.json'
RUN_INPUT = 'inputs/desk_input.json'
CLOSE = 'inputs/closing_price.json'
WORKSHEET = 'worksheet/worksheet.json'
WORKSHEET_VIEW = 'worksheet/worksheet.md'
QUEUE_VERSION = CLAIM_REVIEW_VERSION
MARKET_TIME_ZONE = ZoneInfo('America/New_York')
MAX_PERIOD_AGE = {'annual': 400, 'quarterly': 150}
MAX_CLOSE_AGE = 7
CLOSE_DISCREPANCY = Decimal('0.01')
TERMINAL_GROWTH_STEP = Decimal('0.01')
MATERIAL_DCF_CHANGE = Decimal('0.10')


def finding(check_id, category, severity, message, sources, **details):
    return {
        'id': check_id, 'category': category, 'severity': severity,
        'message': message, 'artifacts': list(sources), 'details': details,
    }


def calendar_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def aware_timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def decimal_value(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def check_freshness(run_input, facts, close):
    started_at = aware_timestamp(run_input.get('started_at'))
    if started_at is None:
        return
    as_of = started_at.astimezone(MARKET_TIME_ZONE).date()
    mode = facts.get('mode', 'annual')
    if facts and mode in MAX_PERIOD_AGE:
        end = calendar_date((facts.get('current_period') or {}).get('end'))
        if end is None:
            yield finding('filing_period_date', 'freshness', 'blocker',
                          'The selected financial reporting period has no valid end date.',
                          (RUN_INPUT, FACTS), mode=mode)
        else:
            age = (as_of - end).days
            limit = MAX_PERIOD_AGE[mode]
            if not 0 <= age <= limit:
                message = (f'The {mode} period ends after the research date.' if age < 0 else
                           f'The {mode} period ended {age} days ago and exceeds the {limit}-day review limit.')
                yield finding('filing_period_age', 'freshness', 'blocker', message, (RUN_INPUT, FACTS),
                              mode=mode, period_end=end.isoformat(), as_of=as_of.isoformat(),
                              age_days=age, max_age_days=limit)
    if not close:
        return
    session = calendar_date(close.get('trading_date') or close.get('date'))
    if session is None:
        yield finding('close_date', 'freshness', 'blocker', 'The reference close has no valid session date.',
                      (RUN_INPUT, CLOSE))
        return
    cutoff = min(aware_timestamp(run_input.get('price_cutoff')) or started_at, started_at)
    cutoff_date = cutoff.astimezone(MARKET_TIME_ZONE).date()
    session_close = aware_timestamp(close.get('regular_session_close'))
    age = (as_of - session).days
    if session > cutoff_date or (session_close is not None and session_close >= cutoff):
        message = 'The reference close session was not completed before the research cutoff.'
    elif age > MAX_CLOSE_AGE:
        message = (f'The reference close is {age} calendar days older than the research date. '
                   'Confirm whether the historical close is appropriate for this draft.')
    else:
        return
    yield finding('close_age', 'freshness', 'blocker', message, (RUN_INPUT, CLOSE),
                  session_date=session.isoformat(), cutoff=cutoff.isoformat(), as_of=as_of.isoformat(),
                  age_days=age, max_age_days=MAX_CLOSE_AGE)


def check_source_conflicts(facts, raw, close):
    for concept, periods in facts.get('concepts', {}).items():
        for period in facts.get('period_keys', ('current', 'prior')):
            row = periods.get(period)
            if not row:
                continue
            taxonomy, separator, tag = row.get('tag', '').partition(':')
            if not separator or not row.get('accn') or not row.get('end') or not row.get('unit'):
                continue
            candidates = raw.get('facts', {}).get(taxonomy, {}).get(tag, {}).get('units', {}).get(row['unit'], [])
            context_keys = ('accn', 'start', 'end')
            values = {decimal_value(candidate.get('val')) for candidate in candidates
                      if all(candidate.get(key) == row.get(key) for key in context_keys)}
            values.discard(None)
            if len(values) > 1:
                yield finding(f'sec_conflict:{concept}:{period}', 'source_conflict', 'blocker',
                              f'SEC facts disagree for {concept.replace("_", " ")} in the same filing and period.',
                              (FACTS, COMPANYFACTS), tag=row['tag'], accession=row['accn'],
                              period_start=row.get('start'), period_end=row['end'], unit=row['unit'],
                              filed=row.get('filed'), filing_url=row.get('filing_url'),
                              values=[str(value) for value in sorted(values)])

    cross_check = close.get('financial_datasets_cross_check') or {}
    session = close.get('trading_date') or close.get('date')
    primary = decimal_value(close.get('close'))
    secondary = decimal_value(cross_check.get('close'))
    if (session and session == cross_check.get('date') and primary is not None and secondary is not None
            and primary > 0 and secondary > 0 and abs(primary - secondary) > CLOSE_DISCREPANCY):
        yield finding('close_provider_discrepancy', 'source_conflict', 'review',
                      'The same-session price cross-check differs by more than USD 0.01. '
                      'Confirm currency and price-adjustment conventions before relying on it.',
                      (CLOSE,), session_date=session, primary_source=close.get('source'),
                      secondary_source=cross_check.get('source'), primary_value=str(primary),
                      secondary_value=str(secondary))


def challenge_valuation(model):
    base_price = decimal_value(model.get('scenarios', {}).get('base', {}).get('dcf', {}).get('implied_price'))
    if base_price is None or base_price <= 0:
        return
    drivers = model.get('assumptions', {}).get('scenarios', {}).get('base', {})
    growth = decimal_value(drivers.get('terminal_growth'))
    wacc = decimal_value(drivers.get('wacc'))
    if growth is None or wacc is None:
        return
    stressed_growth = growth - TERMINAL_GROWTH_STEP
    for cell in model.get('wacc_terminal_growth_sensitivity', []):
        if (decimal_value(cell.get('wacc')), decimal_value(cell.get('terminal_growth'))) != (wacc, stressed_growth):
            continue
        stressed_price = decimal_value(cell.get('implied_price'))
        details = {'base_price': str(base_price), 'wacc': str(wacc), 'base_terminal_growth': str(growth),
                   'stressed_terminal_growth': str(stressed_growth)}
        if stressed_price is None and cell.get('blocker'):
            yield finding('terminal_growth_downside', 'red_team', 'review',
                          'What supports the terminal growth assumption when a one-point reduction blocks valuation?',
                          (WORKSHEET,), **details, sensitivity_blocker=cell['blocker'])
        elif stressed_price is not None:
            downside = (base_price - stressed_price) / base_price
            if downside >= MATERIAL_DCF_CHANGE:
                yield finding('terminal_growth_downside', 'red_team', 'review',
                              f'Cutting terminal growth by one percentage point reduces base DCF value by '
                              f'{downside:.1%}. What evidence supports the base rate?',
                              (WORKSHEET,), **details, stressed_price=str(stressed_price),
                              downside_fraction=str(downside))
        return


def challenge_financials(facts, model):
    def balance_fact(key, period):
        basis = annual_fact(facts, 'revenue', period, 'USD')
        row = facts.get('concepts', {}).get(key, {}).get(period)
        if (basis and row and not row.get('start') and row.get('unit') == 'USD'
                and row.get('end') == basis['end'] and row.get('accn') == basis['accn']):
            return row

    def amounts(*concepts, balance=False):
        rows = [[balance_fact(key, period) if balance else annual_fact(facts, key, period, 'USD') for key in concepts]
                for period in ('prior', 'current')]
        if not all(map(all, rows)):
            return []
        values = [[decimal_value(row.get('val')) for row in period] for period in rows]
        return values if all(value is not None for period in values for value in period) else []

    if cash_basis := amounts('operating_cash_flow', 'net_income'):
        (prior_cash, prior_income), (cash, income) = cash_basis
        if prior_income > 0 and income > 0 and income > prior_income and cash < prior_cash:
            yield finding('cash_conversion_deterioration', 'red_team', 'review',
                          'Annual net income rose while cash from operations fell. Which working-capital or noncash items explain the gap?',
                          (FACTS,), current_cfo=str(cash), prior_cfo=str(prior_cash),
                          current_net_income=str(income), prior_net_income=str(prior_income))
    if capital_basis := amounts('long_term_debt', 'current_debt', 'equity', balance=True):
        (prior_long, prior_current, prior_equity), (long_debt, current_debt, equity) = capital_basis
        if prior_equity > 0 and equity > 0:
            prior_ratio = (prior_long + prior_current) / prior_equity
            ratio = (long_debt + current_debt) / equity
            if ratio - prior_ratio >= Decimal('0.25'):
                yield finding('leverage_deterioration', 'red_team', 'review',
                              'Filed debt-to-equity rose by at least 0.25 times relative to the prior year. What supports refinancing and debt service?',
                              (FACTS,), current_debt_to_equity=str(ratio), prior_debt_to_equity=str(prior_ratio))
    reverse = model.get('reverse_dcf') or {}
    margin_gap = decimal_value(reverse.get('margin_difference'))
    if margin_gap is not None and abs(margin_gap) >= Decimal('0.02'):
        direction = 'above' if margin_gap > 0 else 'below'
        position = 'upside' if margin_gap > 0 else 'downside'
        yield finding('market_margin_countercase', 'red_team', 'review',
                      f'The margin implied by the market is {abs(margin_gap):.1%} of revenue {direction} the base case. '
                      f'What evidence supports the {position} case implied by this gap?',
                      (WORKSHEET, CLOSE), close_date=reverse.get('close_date'),
                      base_margin=reverse['base_operating_margin'], implied_margin=reverse['implied_operating_margin'])


def build(root, worksheet):
    """Check displayed model numbers against the structured worksheet before composition."""
    model_view = root / WORKSHEET_VIEW
    if worksheet and model_view.is_file():
        reconciles = model_view.read_text(encoding='utf-8') == render_worksheet(worksheet)
        reconciliation = 'passed' if reconciles else 'failed'
    else:
        reconciliation = 'unavailable'
    facts = load_object(root / FACTS)
    close = load_object(root / CLOSE)
    run_input = load_object(root / RUN_INPUT)
    items = list(check_freshness(run_input, facts, close))
    items.extend(check_source_conflicts(facts, load_object(root / COMPANYFACTS), close))
    if run_input.get('review_queue_version') == CLAIM_REVIEW_VERSION:
        manager = load_object(root / 'team/review_final.json')
        review_claims = {claim.claim_id: claim.status for claim in narrative_claims(root, manager)
                         if claim.status != ClaimStatus.SUPPORTED}
        if review_claims:
            items.append(finding('narrative_evidence', 'claim_evidence', 'review',
                                 f'{len(review_claims)} narrative claims require an evidence disposition. '
                                 'Review the flagged claims before citing them in the publication.',
                                 ('team/claim_ledger.json', 'team/role_sources.json', 'team/review_final.json'),
                                 claim_statuses=review_claims))
    if reconciliation != 'passed':
        message = ('The rendered worksheet differs from the structured valuation and forecast.' if reconciliation == 'failed'
                   else 'The structured worksheet or its rendered view is unavailable.')
        items.append(finding('worksheet_reconciliation', 'reconciliation', 'blocker', message,
                             (WORKSHEET, WORKSHEET_VIEW)))
    model = worksheet.get('operating_model', {})
    items.extend(challenge_valuation(model))
    if run_input.get('extended_review'):
        items.extend(challenge_financials(facts, model))
        peers = load_object(root / 'inputs/peer_selection.json')
        if override := peers.get('analyst_override'):
            items.append(finding('analyst_peer_override', 'red_team', 'review',
                                 'The analyst set the comparison group. Confirm operating fit and explain any differences that could distort the multiples.',
                                 ('inputs/peer_selection.json',), **override))
    bridge_check = {}
    if 'linked_statements' in model:
        mismatches = list(failures(model))
        linked_cases = model['linked_statements'].get('scenarios', {})
        checked = (any('implied_price' in row['dcf'] for row in model['scenarios'].values())
                   or any(row['rows'] for row in linked_cases.values()))
        bridge_check = {'model_bridge_reconciliation': {
            'status': 'failed' if mismatches else 'passed' if checked else 'unavailable',
            'checks_failed': mismatches,
        }}
        if mismatches:
            items.append(finding('model_bridge_reconciliation', 'reconciliation', 'blocker',
                                 'Forecast or DCF bridges did not reconcile.', (WORKSHEET,), checks=mismatches))
        for case, scenario in linked_cases.items():
            if gap := scenario.get('funding_gap'):
                items.append(finding(f'{case}_financing_shortfall', 'red_team', 'review',
                                     f"The {case} financing plan leaves a cash shortfall in year {scenario['blocked_year']}. "
                                     'Which funding source or operating change covers the gap?',
                                     (WORKSHEET,), year=scenario['blocked_year'], funding_gap_usd=gap))
    return {
        'worksheet_reconciliation': {'status': reconciliation, 'artifacts': [WORKSHEET, WORKSHEET_VIEW]},
        'items': sorted(items, key=lambda item: item['severity'] != 'blocker'),
        **bridge_check,
    }
