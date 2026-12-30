"""Validate analyst-authored thesis tests and catalyst links for a sealed packet."""
from datetime import date
import re

from .operating_model import number
from .research_packet import ClaimStatus


METRICS = {
    'revenue': ('Revenue', 'USD'),
    'revenue_growth_pct': ('Year-over-year revenue growth', '%'),
    'operating_income': ('Operating income', 'USD'),
    'operating_margin_pct': ('Operating margin', '%'),
    'net_income': ('Net income', 'USD'),
    'diluted_eps': ('Diluted EPS', 'USD/share'),
    'operating_cash_flow': ('Operating cash flow', 'USD'),
    'capex': ('Cash capex', 'USD'),
    'unlevered_free_cash_flow': ('Unlevered free cash flow', 'USD'),
}
OPERATORS = {'>=': 'At least', '>': 'Above', '<=': 'At most', '<': 'Below'}
STATUSES = ('Unchanged', 'Strengthening', 'Weakening', 'Broken')
PERIODS = ('annual', 'quarterly')
MAX_ITEMS = 5
IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{1,64}')
THESIS_FIELDS = {'id', 'title', 'statement', 'financial_implication', 'expected_outcome', 'status', 'evidence_ids'}
OUTCOME_FIELDS = {'metric', 'operator', 'target', 'period_kind', 'period_end'}
CATALYST_FIELDS = {'id', 'event', 'expected_date', 'expected_effect', 'thesis_id'}


def supporting_claims(packet):
    return {claim['claim_id']: claim for claim in packet.get('evidence', [])
            if claim.get('status') in (ClaimStatus.VERIFIED, ClaimStatus.SUPPORTED) and claim.get('evidence')}


def review_options(packet):
    return {
        'metrics': {key: {'label': label, 'unit': unit} for key, (label, unit) in METRICS.items()},
        'operators': OPERATORS, 'periods': PERIODS, 'statuses': STATUSES, 'limit': MAX_ITEMS,
        'evidence': [{'id': key, 'text': claim['text'], 'status': claim['status']}
                     for key, claim in supporting_claims(packet).items()],
    }


def identifier(value, label):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f'{label} requires an ID of up to 64 letters, digits, underscores, or hyphens.')
    return value


def text(value, label, limit, *, required):
    if not isinstance(value, str) or len(value.strip()) > limit:
        raise ValueError(f'Enter {label} as text of at most {limit} characters.')
    if required and not value.strip():
        raise ValueError(f'Enter {label}.')
    return value.strip()


def iso_date(value, label, *, required):
    if not required and value == '':
        return ''
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f'Enter {label} as YYYY-MM-DD.') from None
    if value != parsed.isoformat():
        raise ValueError(f'Enter {label} as YYYY-MM-DD.')
    return value


def selection(value, options, label, *, required):
    if isinstance(value, str) and (value in options or (not required and value == '')):
        return value
    raise ValueError(f'Choose {label} from the supported options.')


def thesis(row, evidence, *, complete):
    if not isinstance(row, dict) or row.keys() != THESIS_FIELDS:
        raise ValueError('A tracked thesis requires the thesis, measurement, status, and evidence fields.')
    outcome = row['expected_outcome']
    if not isinstance(outcome, dict) or outcome.keys() != OUTCOME_FIELDS:
        raise ValueError('A thesis outcome requires a metric, threshold, and exact reporting period.')
    evidence_ids = row['evidence_ids']
    if not isinstance(evidence_ids, list) or any(not isinstance(key, str) or key not in evidence for key in evidence_ids):
        raise ValueError('Thesis evidence must use verified or supported claims from this research packet.')
    metric = selection(outcome['metric'], METRICS, 'a thesis metric', required=complete)
    target = outcome['target']
    if complete or target != '':
        target = str(number(target, 'Thesis outcome target'))
    return {
        'id': identifier(row['id'], 'A tracked thesis'),
        'title': text(row['title'], 'a thesis title', 120, required=complete),
        'statement': text(row['statement'], 'the thesis statement', 1400, required=complete),
        'financial_implication': text(row['financial_implication'], 'the financial implication', 500, required=complete),
        'expected_outcome': {
            'metric': metric,
            'operator': selection(outcome['operator'], OPERATORS, 'a threshold comparison', required=complete),
            'target': target,
            'period_kind': selection(outcome['period_kind'], PERIODS, 'annual or quarterly measurement', required=complete),
            'period_end': iso_date(outcome['period_end'], 'the measurement period end', required=complete),
        },
        'status': selection(row['status'], STATUSES, 'the thesis status', required=True),
        'evidence_ids': list(dict.fromkeys(evidence_ids)),
    }


def catalyst(row, thesis_ids, *, complete):
    if not isinstance(row, dict) or row.keys() != CATALYST_FIELDS:
        raise ValueError('A tracked catalyst requires an event, estimated date, expected effect, and thesis link.')
    return {
        'id': identifier(row['id'], 'A tracked catalyst'),
        'event': text(row['event'], 'the catalyst event', 240, required=complete),
        'expected_date': iso_date(row['expected_date'], 'the estimated catalyst date', required=False),
        'expected_effect': text(row['expected_effect'], 'the expected catalyst effect', 500, required=complete),
        'thesis_id': selection(row['thesis_id'], thesis_ids, 'the thesis this catalyst could affect', required=complete),
    }


def validated_tracking(decision, packet, *, complete):
    output = {}
    thesis_ids = set()
    catalyst_ids = set()
    evidence = supporting_claims(packet)
    for field, label in (('investment_thesis', 'thesis'), ('catalysts', 'catalyst')):
        rows = decision[field]
        minimum = int(complete and field == 'investment_thesis')
        if not isinstance(rows, list) or not minimum <= len(rows) <= MAX_ITEMS:
            raise ValueError(f'Enter {minimum} to {MAX_ITEMS} {label} entries.')
        items = []
        ids = thesis_ids if field == 'investment_thesis' else catalyst_ids
        for row in rows:
            # Keep the normalized representation of earlier text-only approvals.
            if isinstance(row, str):
                items.append(text(row, f'the {label}', 1400, required=complete))
                continue
            item = (thesis(row, evidence, complete=complete) if field == 'investment_thesis'
                    else catalyst(row, thesis_ids, complete=complete))
            if item['id'] in ids:
                raise ValueError(f'Each tracked {label} needs a unique ID.')
            ids.add(item['id'])
            items.append(item)
        output[field] = items
    return output
