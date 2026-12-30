"""Build the versioned Analyst Research Packet from one completed run."""
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any
import json

from integrated_desk.evidence.desk_verifier import report_numbers
from integrated_desk.evidence.quote_matching import direct_quote_matches
from . import dashboard


PACKET_NAME = 'research_packet.json'
CLAIM_REVIEW_VERSION = 2


class ClaimType(StrEnum):
    REPORTED_FACT = 'Reported Fact'
    CALCULATED_METRIC = 'Calculated Metric'
    ANALYST_ESTIMATE = 'Analyst Estimate'
    ANALYST_ASSUMPTION = 'Analyst Assumption'
    EXTERNAL_ESTIMATE = 'External Estimate'
    ANALYST_JUDGMENT = 'Analyst Judgment'


class ClaimStatus(StrEnum):
    VERIFIED = 'VERIFIED'
    SUPPORTED = 'SUPPORTED'
    PARTIALLY_SUPPORTED = 'PARTIALLY_SUPPORTED'
    UNRESOLVED = 'UNRESOLVED'
    CONFLICTING = 'CONFLICTING'
    REJECTED = 'REJECTED'


@dataclass(frozen=True)
class ClaimEvidence:
    claim_id: str
    text: str
    scope: str
    claim_type: ClaimType | None
    status: ClaimStatus
    evidence: list[dict[str, Any]]
    calculation: dict[str, Any] | None = None
    review_note: str | None = None
    confidence: str | None = None


@dataclass(frozen=True)
class ResearchPacket:
    schema_version: int
    company_profile: dict[str, Any]
    market_data: dict[str, Any]
    historical_financials: dict[str, Any]
    assumptions: dict[str, Any]
    forecasts: dict[str, Any]
    valuation: dict[str, Any]
    thesis: dict[str, Any]
    catalysts: list[dict[str, Any]]
    risks: list[dict[str, Any]]
    evidence: list[ClaimEvidence]
    analyst_guardrails: dict[str, Any]
    blockers: dict[str, str]
    artifacts: dict[str, str]


def load_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError(f'Expected a JSON object in {path.name}')
    return data


def narrative_claims(root, manager_review, provenance=dict, *, review_citations=True):
    records = load_object(root / 'team/role_sources.json') if review_citations else {}
    for claim in load_object(root / 'team/claim_ledger.json').get('claims', []):
        citations = [provenance(row) for row in claim.get('evidence', []) if row.get('source_id')]
        section_clear = manager_review.get(claim.get('part')) == []
        status = ClaimStatus.SUPPORTED if citations and section_clear else ClaimStatus.UNRESOLVED
        classification = None
        if review_citations:
            for citation in citations:
                source = records.get(citation['source_id'], {})
                excerpt = citation.get('quote') or ''
                citation['excerpt_matches'] = direct_quote_matches(excerpt, source.get('quote', '')) if source else None
            matches = [row for row in citations if row['excerpt_matches'] is True]
            if matches:
                status = (ClaimStatus.SUPPORTED if section_clear and len(matches) == len(citations)
                          else ClaimStatus.PARTIALLY_SUPPORTED)
            elif any(row['excerpt_matches'] is False for row in citations):
                status = ClaimStatus.REJECTED
            else:
                status = ClaimStatus.UNRESOLVED
            if claim['text'].lstrip().lower().startswith('insight:'):
                classification = ClaimType.ANALYST_JUDGMENT
            elif any(row.get('kind') == 'line' and direct_quote_matches(claim['text'], row['quote'])
                     for row in matches):
                classification = ClaimType.REPORTED_FACT
        yield ClaimEvidence(
            claim_id=claim['claim_id'], text=claim['text'], scope='narrative', claim_type=classification,
            status=status, evidence=citations,
            review_note='Narrative support reflects citation and section review. Numeric checks are recorded separately.')


def collect_claims(root, verifier, manager_review, filings, ledger, *, review_citations=False):
    filing_dates = {row['accessionNumber']: row.get('filingDate')
                    for row in filings.values() if row.get('accessionNumber')}

    def provenance(source):
        item = dict(source)
        accession = item.get('filing') or item.get('accession')
        if accession:
            filing = ledger.get(accession, {})
            item['source_date'] = item.get('filed') or filing_dates.get(accession)
            item['source_urls'] = filing.get('documents', [])
        return item

    claims = []
    draft = root / 'team/report.md'
    marks = verifier.get('marks', [])
    if draft.is_file() and marks:
        entries = report_numbers(draft.read_text(encoding='utf-8'))
        for entry, mark in zip(entries, marks, strict=True):
            if entry['id'] != mark['id']:
                raise ValueError('Analyst Guardrails marks do not match draft claim order')
            source = entry.get('source', {})
            calculation = None
            if entry['kind'] == 'ratio':
                calculation = {'expression': entry.get('expression'), 'definition': entry.get('definition'),
                               'value': entry['value'], 'decimal_places': entry.get('decimal_places'),
                               'inputs': entry.get('inputs', [])}
                evidence = [provenance(row['source']) for row in calculation['inputs']]
                claim_type = ClaimType.CALCULATED_METRIC
            else:
                evidence = [provenance(source)] if source else []
                claim_type = (ClaimType.REPORTED_FACT if source.get('kind') in ('line', 'tag') else None)
            status = {'correct': ClaimStatus.VERIFIED, 'wrong': ClaimStatus.REJECTED,
                      'unsupported': ClaimStatus.UNRESOLVED}.get(mark.get('mark'), ClaimStatus.UNRESOLVED)
            if (status == ClaimStatus.VERIFIED and mark.get('review_method') != 'statement_reconciliation'
                    and not verifier.get('semantic_completed')):
                status = ClaimStatus.UNRESOLVED
            claims.append(ClaimEvidence(
                claim_id=entry['id'], text=entry.get('claim') or entry.get('definition') or entry['display'],
                scope='numeric', claim_type=claim_type, status=status, evidence=evidence,
                calculation=calculation, review_note=mark.get('reason')))

    claims.extend(narrative_claims(root, manager_review, provenance, review_citations=review_citations))
    return claims


def build(root: Path) -> dict[str, Any]:
    status = load_object(root / 'status.json')
    inputs = load_object(root / 'inputs/desk_input.json')
    company = load_object(root / 'team/company.json')
    facts = load_object(root / 'team/facts.json')
    worksheet = load_object(root / 'worksheet/worksheet.json')
    verifier = load_object(root / 'team/verifier_output.json')
    manager_review = load_object(root / 'team/review_final.json')
    team_status = load_object(root / 'team/run_status.json')
    advisor = load_object(root / 'team/investment_advisor.json')
    filings = load_object(root / 'team/selected_filings.json')
    ledger = load_object(root / 'filings_read.json')
    close = load_object(root / 'inputs/closing_price.json')
    market_history = load_object(root / 'inputs/stock_history.json')
    wrds = load_object(root / 'inputs/wrds_market.json')
    subject_profile = load_object(root / 'inputs/peer_selection.json').get('subject', {})
    dashboard_metrics = dashboard.build(root / 'team', inputs['ticker'], facts, close, market_history, subject_profile,
                                        forward_eps=wrds.get('forward_eps'))
    from .publication_review import review
    review_data = review(root)
    expanded_evidence = inputs.get('review_queue_version') == CLAIM_REVIEW_VERSION
    artifact_paths = {
        'filing_index': 'filings_read.json', 'selected_filings': 'team/selected_filings.json',
        'sec_response_index': 'sec_cache/index.json', 'raw_xbrl': 'team/companyfacts_raw.json',
        'historical_facts': 'team/facts.json', 'quarterly_facts': 'team/quarterly_facts.json',
        'market_close': 'inputs/closing_price.json',
        'stock_history': 'inputs/stock_history.json',
        'wrds_market': 'inputs/wrds_market.json',
        'peer_selection': 'inputs/peer_selection.json', 'model_rules': 'inputs/worksheet_rules.json',
        'forecast_assumptions': 'inputs/forecast_assumptions.json',
        'analyst_instructions': 'inputs/analyst_instructions.json',
        'valuation_policy': 'inputs/valuation_policy.json',
        'forecast_assumption_review': 'team/forecast_assumption_review.json',
        'worksheet': 'worksheet/worksheet.json', 'analyst_draft': 'team/report.md',
        'narrative_claims': 'team/claim_ledger.json', 'numeric_review': 'team/verifier_output.json',
        'manager_review': 'team/review_final.json', 'current_report': 'final_report.md',
    }
    blockers = {
        **status.get('decision_blockers', {}),
        'publication': 'Analyst approval and a publication report are pending.',
        **{f'dashboard_{key}': row['blocker'] for key, row in dashboard_metrics.items() if row.get('blocker')},
    }
    if reason := market_history.get('blocker'):
        blockers['stock_history'] = reason
    model = worksheet.get('operating_model', {})
    model_scenarios = model.get('scenarios', {})
    if not model_scenarios:
        blockers['operating_forecast'] = model.get('blocker', 'Operating forecast unavailable.')
    else:
        linked = model.get('linked_statements', {})
        if reason := linked.get('blocker'):
            blockers['linked_statements'] = reason
        for name, scenario in linked.get('scenarios', {}).items():
            if reason := scenario.get('blocker'):
                blockers[f'linked_statements_{name}'] = f"Year {scenario['blocked_year']}. {reason}"
        for name, scenario in model_scenarios.items():
            if reason := scenario['dcf'].get('blocker'):
                blockers[f'dcf_{name}'] = reason
        if reason := model['reverse_dcf'].get('blocker'):
            blockers['reverse_dcf'] = reason
    summary = worksheet.get('valuation_summary')
    if summary:
        blockers.update({f'valuation_weight_{key}': reason
                         for key, reason in summary['selected_method_blockers'].items()})
    packet = asdict(ResearchPacket(
        schema_version=2 if expanded_evidence else 1,
        company_profile={
            'ticker': inputs['ticker'], 'name': company.get('title'), 'cik': company.get('cik'),
            'as_of': inputs['started_at'],
        },
        market_data={'dated_close': close or None,
                     'scenario_price': inputs.get('price') if not close else None,
                     'dashboard_metrics': dashboard_metrics,
                     **({'stock_history': market_history} if market_history else {})},
        historical_financials=facts,
        assumptions={'claim_type': ClaimType.ANALYST_ASSUMPTION,
                     'basis': model.get('assumption_basis'), 'eps_basis': 'Desk defaults for EPS methods',
                     'valuation_rules': worksheet.get('rules', {}), 'operating_model': model.get('assumptions'),
                     'operating_model_review': load_object(root / 'team/forecast_assumption_review.json')},
        forecasts={'operating_forecast': {
            'annual_revenue': model['annual_revenue'],
            'scenarios': {name: row['forecast'] for name, row in model_scenarios.items()},
            'limitations': model['limitations'],
        } if model_scenarios else None,
            **({'linked_statements': model['linked_statements']} if 'linked_statements' in model else {})},
        valuation={'claim_type': ClaimType.ANALYST_ESTIMATE,
                   'methods': worksheet.get('decision_valuations', {}),
                   'enterprise_comparables': worksheet.get('enterprise_comparables', {}),
                   'dcf': {name: row['dcf'] for name, row in model_scenarios.items()},
                   'dcf_valuation_date': model.get('valuation_date'),
                   'calculation_trace': model.get('calculation_trace'),
                   'reverse_dcf': model.get('reverse_dcf'),
                   'wacc_terminal_growth_sensitivity': model.get('wacc_terminal_growth_sensitivity'),
                   'summary': summary,
                   'target_price': None},
        thesis={'draft_statement': advisor.get('thesis'), 'draft_rating': advisor.get('recommendation'),
                'deciding_metric_id': advisor.get('deciding_metric_id'),
                'analyst_approval': 'pending'},
        catalysts=[],
        risks=[],
        evidence=collect_claims(root, verifier, manager_review, filings, ledger,
                                review_citations=expanded_evidence),
        analyst_guardrails={
            'run_status': team_status.get('status'), 'manager_findings': manager_review,
            'semantic_completed': verifier.get('semantic_completed', False),
            'decision_status': status.get('client_recommendation_status'),
            'publication_review': review_data,
            **({'extended_review': True} if inputs.get('extended_review') else {}),
        },
        blockers=blockers,
        artifacts={key: path for key, path in artifact_paths.items() if (root / path).is_file()},
    ))
    if expanded_evidence:
        from .model_evidence import model_claims
        packet['evidence'].extend(asdict(claim) for claim in model_claims(packet))
    return packet
