"""Bind material model claims to the saved forecast, assumptions and sources."""
from dataclasses import asdict

from . import operating_model, valuation_summary
from .research_packet import ClaimEvidence, ClaimStatus, ClaimType


WORKSHEET = 'worksheet/worksheet.json'
DRIVER_LABELS = {
    'revenue_growth': 'Revenue growth', 'operating_margin': 'Operating margin',
    'cash_tax_rate': 'Cash tax rate', 'depreciation_and_amortization_to_sales': 'D&A / revenue',
    'capex_to_sales': 'Capex / revenue', 'operating_nwc_to_sales': 'Operating NWC / revenue',
    'wacc': 'WACC', 'terminal_growth': 'Terminal growth',
}


def model_claims(packet):
    valuation = packet['valuation']
    market = packet['market_data']
    forecast = packet['forecasts'].get('operating_forecast') or {}
    queue = packet['analyst_guardrails']['publication_review'].get('review_queue', {})
    findings = {item['id']: item for item in queue.get('items', [])}
    reconciled = queue.get('worksheet_reconciliation', {}).get('status') == 'passed'
    status = ClaimStatus.VERIFIED if reconciled else ClaimStatus.UNRESOLVED
    revenue_conflict = findings.get('sec_conflict:revenue:current')
    filing_date_finding = findings.get('filing_period_age') or findings.get('filing_period_date')
    dcf_status = status
    if revenue_conflict:
        dcf_status = ClaimStatus.CONFLICTING
    elif filing_date_finding or 'model_bridge_reconciliation' in findings:
        dcf_status = ClaimStatus.UNRESOLVED
    if close := market.get('dated_close'):
        session = close.get('trading_date') or close.get('date')
        conflict = findings.get('close_provider_discrepancy')
        date_finding = findings.get('close_age') or findings.get('close_date')
        reason = conflict or date_finding or {}
        close_status = (ClaimStatus.CONFLICTING if conflict else ClaimStatus.UNRESOLVED
                        if date_finding or not session else ClaimStatus.SUPPORTED)
        yield ClaimEvidence(
            'market:reference_close', 'Reference close', 'market', ClaimType.REPORTED_FACT,
            close_status,
            [{'artifact': 'inputs/closing_price.json', 'source': close.get('source'),
              'source_url': close.get('source_url'), 'source_date': session,
              'value': close.get('close'), 'unit': 'USD/share'}],
            review_note=reason.get('message'),
        )

    if anchor := forecast.get('annual_revenue'):
        source = anchor['source']
        reason = revenue_conflict or filing_date_finding or {}
        anchor_status = ClaimStatus.SUPPORTED
        if revenue_conflict:
            anchor_status = ClaimStatus.CONFLICTING
        elif filing_date_finding:
            anchor_status = ClaimStatus.UNRESOLVED
        yield ClaimEvidence(
            'model:opening_revenue', 'Opening annual revenue for the operating forecast', 'model',
            ClaimType.REPORTED_FACT, anchor_status,
            [{'artifact': 'team/facts.json', 'source': 'SEC EDGAR', 'filing': source['accn'],
              'tag': source['tag'], 'source_url': source['filing_url'], 'source_date': source['filed'],
              'period_start': source['start'], 'period_end': source['end'],
              'value': anchor['value'], 'unit': 'USD'}],
            review_note=reason.get('message'),
        )

    assumptions = packet['assumptions'].get('operating_model') or {}
    extended = packet['analyst_guardrails'].get('extended_review')
    driver_labels = DRIVER_LABELS if extended else {key: DRIVER_LABELS[key] for key in ('wacc', 'terminal_growth')}
    for case, rows in forecast.get('scenarios', {}).items():
        drivers = assumptions['scenarios'][case]
        for driver, label in driver_labels.items():
            yield ClaimEvidence(
                f'model:{case}:{driver}', f'{case.title()} {label}', 'model',
                ClaimType.ANALYST_ASSUMPTION, ClaimStatus.SUPPORTED,
                [{'artifact': WORKSHEET, 'field': f'operating_model.assumptions.scenarios.{case}.{driver}',
                  'source': packet['assumptions'].get('basis'), 'value': drivers[driver], 'unit': 'decimal rate'}],
                review_note='The saved driver is an assumption subject to analyst review.',
            )
        dcf = valuation['dcf'][case]
        if 'implied_price' in dcf:
            yield ClaimEvidence(
                f'model:{case}:dcf', f'{case.title()} DCF implied value', 'model',
                ClaimType.ANALYST_ESTIMATE, dcf_status,
                [{'artifact': WORKSHEET, 'field': f'operating_model.scenarios.{case}.dcf',
                  'period_end': valuation['dcf_valuation_date'],
                  'claim_ids': ['model:opening_revenue', *(f'model:{case}:{driver}' for driver in driver_labels)]}],
                calculation={'expression': 'Equity value / diluted shares', 'value': dcf['implied_price'],
                             'unit': 'USD/share', 'inputs': {
                                 **{key: dcf[key] for key in ('equity_value', 'diluted_shares', 'enterprise_value',
                                                             'net_debt', 'discounted_forecast_ufcf',
                                                             'discounted_terminal_value')},
                                 'forecast_ufcf': [row['unlevered_free_cash_flow'] for row in rows],
                             }},
                review_note='Verification checks model consistency. The result depends on the stated assumptions.',
            )

    reverse = valuation.get('reverse_dcf') or {}
    if extended and close and 'implied_operating_margin' in reverse:
        yield ClaimEvidence(
            'model:reverse_dcf', 'Market-implied operating margin', 'diagnostic', ClaimType.ANALYST_ESTIMATE,
            close_status if close_status != ClaimStatus.SUPPORTED else dcf_status,
            [{'artifact': WORKSHEET, 'field': 'operating_model.reverse_dcf',
              'source_date': reverse['close_date'], 'claim_ids': ['market:reference_close', 'model:base:operating_margin']}],
            calculation={'expression': reverse['method'], 'value': reverse['implied_operating_margin'],
                         'unit': 'decimal rate', 'inputs': {
                             key: reverse[key] for key in ('market_close', 'base_operating_margin', 'margin_difference')}},
            review_note='The solved margin is a diagnostic rather than a forecast or external consensus.',
        )

    summary = valuation.get('summary') or {}
    if (value := summary.get('weighted_indication')) is not None:
        selected = {key: row for key, row in summary['methods'].items() if row['selected']}
        yield ClaimEvidence(
            'model:weighted_valuation', 'Weighted valuation indication', 'model',
            ClaimType.ANALYST_ESTIMATE, dcf_status if 'dcf' in selected else status,
            [{'artifact': WORKSHEET, 'field': f'valuation_summary.methods.{key}',
              'source': row['label'], 'period_end': row.get('basis_date'),
              **({'claim_ids': ['model:base:dcf']} if key == 'dcf' else {})}
             for key, row in selected.items()],
            calculation={'expression': 'Sum of central method values multiplied by their weights',
                         'value': value, 'unit': 'USD/share',
                         'inputs': {key: {field: row[field] for field in ('central', 'weight_pct', 'rationale')}
                                    for key, row in selected.items()}},
            review_note='The analyst sets the final target price during sign-off.',
        )


def validate(packet):
    """Recompute the valuation summary and operating outputs used by the renderer."""
    valuation = packet['valuation']
    forecast = packet['forecasts'].get('operating_forecast')
    close = packet['market_data'].get('dated_close')
    assumptions = packet['assumptions'].get('operating_model')
    model = operating_model.compute(packet['historical_financials'], assumptions, close)
    scenarios = model.get('scenarios', {})
    if scenarios:
        expected_forecast = {'annual_revenue': model['annual_revenue'], 'limitations': model['limitations'],
                             'scenarios': {case: row['forecast'] for case, row in scenarios.items()}}
        if (forecast != expected_forecast
                or valuation['dcf'] != {case: row['dcf'] for case, row in scenarios.items()}
                or any(valuation[field] != model[field] for field in (
                    'reverse_dcf', 'wacc_terminal_growth_sensitivity', 'calculation_trace'))
                or valuation['dcf_valuation_date'] != model['valuation_date']):
            raise ValueError('The forecast or DCF in the research packet differs from the saved model inputs.')
    elif forecast or valuation['dcf']:
        raise ValueError('The research packet contains a forecast without a reproducible operating basis.')

    summary = valuation.get('summary')
    if summary:
        policy = {key: {'weight_pct': method['weight_pct'], 'rationale': method['rationale']}
                  for key, method in summary['methods'].items() if method['rationale'] is not None}
        worksheet = {
            'operating_model': model if scenarios else {'blocker': packet['blockers'].get('operating_forecast')},
            'enterprise_comparables': valuation['enterprise_comparables'],
            'decision_valuations': valuation['methods'],
        }
        if summary != valuation_summary.compute(worksheet, policy or None, close):
            raise ValueError('The research packet valuation summary differs from the underlying methods and weights.')

    expected = [asdict(claim) for claim in model_claims(packet)]
    if expected != [claim for claim in packet['evidence'] if claim.get('scope') in ('model', 'market', 'diagnostic')]:
        raise ValueError('The research packet claim records differ from the model and market outputs.')
