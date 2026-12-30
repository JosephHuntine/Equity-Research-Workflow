"""Evidence-backed forecast proposals generated under Analyst Guardrails."""
from dataclasses import fields
from decimal import Decimal
from .annual_evidence import AnnualEvidence, reported_value
from .operating_model import Drivers, SCENARIOS, number, parse_assumptions
from .research_packet import load_object
from .storage import put
from .valuation import annual_fact, evidence

ROLE = 'Forecast Analyst'
REVIEW_FILE = 'forecast_assumption_review.json'
RATES = [field.name for field in fields(Drivers)]
REQUIRED_EVIDENCE = {
    'revenue_growth': 'historical_revenue_growth',
    'operating_margin': 'historical_operating_margin',
    'cash_tax_rate': 'historical_cash_tax_rate',
    'depreciation_and_amortization_to_sales': 'historical_da_to_sales',
    'capex_to_sales': 'historical_capex_to_sales',
    'operating_nwc_to_sales': 'historical_operating_nwc_to_sales',
    'wacc': 'wacc_policy',
    'terminal_growth': 'terminal_growth_policy',
}
MAX_CHANGE = {
    'revenue_growth': Decimal('.20'), 'operating_margin': Decimal('.15'),
    'cash_tax_rate': Decimal('.10'), 'depreciation_and_amortization_to_sales': Decimal('.10'),
    'capex_to_sales': Decimal('.15'), 'operating_nwc_to_sales': Decimal('.15'),
}
LINE_ITEM = {
    'type': 'object', 'additionalProperties': False,
    'required': ['value', 'rationale'],
    'properties': {'value': {'type': 'number'}, 'rationale': {'type': 'string'}},
}
CASE = {'type': 'object', 'additionalProperties': False, 'required': RATES,
        'properties': {rate: LINE_ITEM for rate in RATES}}
PROPOSAL_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': list(SCENARIOS),
                   'properties': {scenario: CASE for scenario in SCENARIOS}}


def anchors(facts, raw):
    if facts.get('mode', 'annual') != 'annual':
        raise ValueError('Forecast proposals require matched annual SEC facts.')
    current = annual_fact(facts, 'revenue', 'current', 'USD')
    prior = annual_fact(facts, 'revenue', 'prior', 'USD')
    ebit = annual_fact(facts, 'operating_income', 'current', 'USD')
    capex = annual_fact(facts, 'capex', 'current', 'USD')
    if not all((current, prior, ebit, capex)):
        raise ValueError('Forecast proposals need annual revenue, prior revenue, EBIT, and capex.')
    if any(row['accn'] != current['accn'] for row in (ebit, capex)):
        raise ValueError('Current revenue, EBIT, and capex must come from the same annual accession.')
    annual = AnnualEvidence(raw, current['accn'], int(facts['cik']), current['start'], current['end'])
    exact = annual.find

    cash = exact(('CashAndCashEquivalentsAtCarryingValue',))
    debt_rows = annual.debt_rows()
    shares = exact(('WeightedAverageNumberOfDilutedSharesOutstanding',), unit='shares', duration=True)
    receivable = exact(('AccountsReceivableNetCurrent', 'AccountsNotesAndOtherReceivablesNetCurrent',
                        'ReceivablesNetCurrent'))
    inventory = exact(('InventoryNet',))
    payable = exact(('AccountsPayableCurrent',))
    depreciation = exact(('DepreciationDepletionAndAmortization', 'DepreciationDepletionAndAmortizationPropertyPlantAndEquipment',
                          'Depreciation'), duration=True)
    tax = exact(('IncomeTaxesPaidNet',), duration=True)
    pretax = exact(('IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest',
                    'IncomeLossFromContinuingOperationsBeforeIncomeTaxes'), duration=True)

    sales, last_sales, pretax_income = reported_value(current), reported_value(prior), reported_value(pretax)
    if min(sales, last_sales, pretax_income) <= 0:
        raise ValueError('Historical revenue and pretax income must be positive to anchor these assumptions.')
    if min(reported_value(cash), reported_value(capex), reported_value(depreciation), reported_value(tax), *(reported_value(row) for row in debt_rows)) < 0 or reported_value(shares) <= 0:
        raise ValueError('Historical cash, debt, capex, depreciation, taxes, or diluted shares failed the sign check.')
    nwc = reported_value(receivable) + reported_value(inventory) - reported_value(payable)
    nwc_basis = 'Operating NWC proxy: receivables plus inventory less accounts payable.'
    if receivable['tag'] == 'us-gaap:ReceivablesNetCurrent':
        nwc_basis += ' The broader net current receivables tag may include nontrade balances.'

    def item(value, detail, *rows):
        return {'value': str(value), 'basis': detail, 'sources': [evidence(row) for row in rows]}

    return {
        'opening_operating_nwc': item(nwc, nwc_basis, receivable, inventory, payable),
        'debt': item(sum(reported_value(row) for row in debt_rows), 'Reported carrying debt included in the bridge. Other financing claims require review.', *debt_rows),
        'cash': item(reported_value(cash), 'Reported cash and cash equivalents.', cash),
        'diluted_shares': item(reported_value(shares), 'Fiscal-year diluted weighted-average shares used as a proxy for current fully diluted shares.', shares),
        'historical_revenue_growth': item(sales / last_sales - 1, 'Matched annual revenue growth.', current, prior),
        'historical_operating_margin': item(reported_value(ebit) / sales, 'Annual EBIT divided by revenue.', ebit, current),
        'historical_cash_tax_rate': item(reported_value(tax) / pretax_income, 'Historical cash taxes paid divided by pretax income. Timing may differ.', tax, pretax),
        'historical_da_to_sales': item(reported_value(depreciation) / sales, 'Disclosed depreciation or D&A divided by revenue. Scope follows the cited XBRL tag.', depreciation, current),
        'historical_capex_to_sales': item(reported_value(capex) / sales, 'Cash capex divided by annual revenue.', capex, current),
        'historical_operating_nwc_to_sales': item(nwc / sales, 'Operating NWC proxy divided by annual revenue.', receivable, inventory, payable, current),
        'wacc_policy': {'basis': 'Analyst judgment range of 5% to 25%. A market-calibrated cost of capital was not measured.', 'sources': []},
        'terminal_growth_policy': {'basis': 'Long-run growth policy of 0% to 4%, below WACC.', 'sources': []},
    }


def reviewed_claims(team):
    manager = load_object(team / 'review_final.json')
    ledger = load_object(team / 'claim_ledger.json')
    claims = {}
    for row in ledger.get('claims', []):
        if row.get('evidence') and manager.get(row.get('part')) == []:
            claims[row['claim_id']] = {'text': row['text'], 'evidence': row['evidence']}
    return dict(list(claims.items())[:10])


def bind_required_anchors(proposal):
    return {
        case: {
            rate: {**proposal[case][rate],
                   'evidence_ids': [REQUIRED_EVIDENCE[rate]]}
            for rate in RATES
        }
        for case in SCENARIOS
    }


def validate_proposal(proposal, baseline, claims):
    config = {'years': 5, 'scenarios': {}, **{field: baseline[field]['value']
              for field in ('opening_operating_nwc', 'debt', 'cash', 'diluted_shares')}}
    allowed_ids = set(baseline) | set(claims)
    for case in SCENARIOS:
        rates = {}
        for rate in RATES:
            row = proposal[case][rate]
            driver_id = REQUIRED_EVIDENCE[rate]
            ids = set(row['evidence_ids'])
            if not ids <= allowed_ids or driver_id not in ids:
                raise ValueError(f'{case}.{rate} lacks an accepted evidence anchor.')
            if not row['rationale'].strip():
                raise ValueError(f'{case}.{rate} lacks an analyst rationale.')
            value = number(row['value'], rate)
            if rate in MAX_CHANGE and abs(value - Decimal(baseline[driver_id]['value'])) > MAX_CHANGE[rate]:
                raise ValueError(f'{case}.{rate} deviates from its observed anchor beyond the review limit.')
            if rate == 'wacc' and not Decimal('.05') <= value <= Decimal('.25'):
                raise ValueError(f'{case}.wacc falls outside the analyst policy range.')
            if rate == 'terminal_growth' and not 0 <= value <= Decimal('.04'):
                raise ValueError(f'{case}.terminal_growth falls outside the analyst policy range.')
            rates[rate] = str(value)
        config['scenarios'][case] = rates
    parsed = parse_assumptions(config)
    bear, base, bull = (parsed.scenarios[name] for name in SCENARIOS)
    if not (bear.revenue_growth <= base.revenue_growth <= bull.revenue_growth
            and bear.operating_margin <= base.operating_margin <= bull.operating_margin
            and bear.wacc >= base.wacc >= bull.wacc
            and bear.terminal_growth <= base.terminal_growth <= bull.terminal_growth):
        raise ValueError('Bear, base, and bull growth, margins, and discount-rate assumptions are inconsistent.')
    return config


def inputs_from_review(team, facts, raw):
    review = load_object(team / REVIEW_FILE)
    if not review or review.get('status') != 'accepted_for_scenario_modeling':
        return None
    expected_anchors, expected_claims = anchors(facts, raw), reviewed_claims(team)
    if review['anchors'] != expected_anchors or review['reviewed_claims'] != expected_claims:
        raise ValueError('Forecast assumptions no longer match the saved evidence and reviewed narrative.')
    bound = bind_required_anchors(review['model_proposal'])
    if review['proposal'] != bound:
        raise ValueError('Forecast proposal differs from its original response and required source bindings.')
    return validate_proposal(bound, expected_anchors, expected_claims)


def propose(team, key, *, calls_factory=None):
    """Request estimates only after the filing bridge is complete."""
    try:
        facts = load_object(team / 'facts.json')
        raw = load_object(team / 'companyfacts_raw.json')
        baseline, claims = anchors(facts, raw), reviewed_claims(team)
    except (ValueError, KeyError) as error:
        put(team / REVIEW_FILE, {'status': 'blocked', 'reason': str(error)})
        return
    if not key:
        put(team / REVIEW_FILE, {'status': 'blocked', 'reason': 'Forecast Analyst is unavailable without Gemini credentials.'})
        return
    if calls_factory is None:
        from integrated_desk.agents.team_runtime import SingleCalls
        calls_factory = SingleCalls
    calls = calls_factory(key, team)
    packet = {'anchors': baseline, 'reviewed_claims': claims,
              'required_evidence': REQUIRED_EVIDENCE,
              'maximum_absolute_departures': {k: str(v) for k, v in MAX_CHANGE.items()}}
    for attempt in range(2):
        try:
            original = calls.call(ROLE, packet, PROPOSAL_SCHEMA)
        except RuntimeError as error:
            put(team / REVIEW_FILE, {'status': 'blocked', 'reason': str(error)})
            return
        try:
            proposal = bind_required_anchors(original)
            validate_proposal(proposal, baseline, claims)
        except (ValueError, KeyError) as error:
            reason = str(error)
            if attempt == 0:
                packet['repair_feedback'] = reason
                continue
            put(team / REVIEW_FILE, {'status': 'blocked', 'reason': reason})
            return
        put(team / REVIEW_FILE, {'status': 'accepted_for_scenario_modeling', 'anchors': baseline,
                                  'reviewed_claims': claims, 'model_proposal': original, 'proposal': proposal})
        return
