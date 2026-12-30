"""Reconcile worksheet valuation ranges using an explicit analyst methodology policy."""
from decimal import Decimal, localcontext

POLICY_FILE = 'valuation_policy.json'
METHODS = {
    'dcf': ('Unlevered DCF', 'Bear, base and bull operating scenarios'),
    'ev_revenue': ('EV / revenue', 'Low, median and high observed peer multiples'),
    'ev_ebitda': ('EV / EBITDA', 'Low, median and high observed peer multiples'),
    'market_comparables': ('P/E comparables', 'Downside and base EPS scenarios'),
    'pro_forma': ('Capitalized earnings', 'Downside and base EPS scenarios'),
}


def parse_policy(data):
    """Validate analyst-selected weights in whole percentage points."""
    if not isinstance(data, dict) or not data or data.keys() - METHODS.keys():
        raise ValueError('Use one or more supported valuation method IDs: ' + ', '.join(METHODS))
    policy = {}
    for key, row in data.items():
        if not isinstance(row, dict) or row.keys() != {'weight_pct', 'rationale'}:
            raise ValueError(f'{key} requires weight_pct and rationale.')
        weight, rationale = row['weight_pct'], row['rationale']
        if type(weight) is not int or not 0 <= weight <= 100:
            raise ValueError(f'{key} weight_pct must be a whole percent from 0 to 100.')
        if not isinstance(rationale, str) or not 1 <= len(rationale.strip()) <= 500:
            raise ValueError(f'{key} requires a rationale of up to 500 characters.')
        policy[key] = {'weight_pct': weight, 'rationale': ' '.join(rationale.split())}
    if sum(row['weight_pct'] for row in policy.values()) != 100:
        raise ValueError('Valuation weights must total 100%.')
    return policy


def price_range(low, central, high, blocker=None):
    if blocker:
        return {'blocker': blocker}
    if any(value is None for value in (low, central, high)):
        return {'blocker': 'The worksheet did not produce all required valuation points.'}
    low, central, high = (Decimal(str(value)) for value in (low, central, high))
    if not all(value.is_finite() for value in (low, central, high)):
        return {'blocker': 'The worksheet did not produce finite valuation points.'}
    if not low <= central <= high:
        return {'blocker': 'The valuation points are out of order. Review the underlying scenarios.'}
    return {'low': str(low), 'central': str(central), 'high': str(high)}


def compute(worksheet, policy_data, close):
    policy = parse_policy(policy_data) if policy_data is not None else {}
    model = worksheet.get('operating_model', {})
    dcfs = [model.get('scenarios', {}).get(name, {}).get('dcf', {}) for name in ('bear', 'base', 'bull')]
    dcf_blocker = model.get('blocker') or next(
        (f'{name.title()}: {row["blocker"]}' for name, row in zip(('bear', 'base', 'bull'), dcfs, strict=True)
         if row.get('blocker')), None)
    methods = {'dcf': price_range(*(row.get('implied_price') for row in dcfs), blocker=dcf_blocker)}
    methods['dcf']['basis_date'] = model.get('valuation_date')

    enterprise = worksheet.get('enterprise_comparables', {})
    for key in ('ev_revenue', 'ev_ebitda'):
        method = enterprise.get('methods', {}).get(key, {})
        points = method.get('range', {})
        prices = [points.get(point, {}).get('implied_price') for point in ('low', 'median', 'high')]
        methods[key] = price_range(*prices, blocker=enterprise.get('blocker') or method.get('blocker'))
        methods[key]['basis_date'] = enterprise.get('trading_date')

    for key in ('market_comparables', 'pro_forma'):
        method = worksheet.get('decision_valuations', {}).get(key, {})
        methods[key] = price_range(method.get('downside'), method.get('base'), method.get('base'),
                                   blocker=method.get('reason'))
        if key == 'market_comparables':
            peers = method.get('assumptions', {}).get('peers', {})
            methods[key]['basis_date'] = next(iter(peers.values()), {}).get('close', {}).get('trading_date')

    selected = {}
    selected_blockers = {}
    for key, method in methods.items():
        label, basis = METHODS[key]
        choice = policy.get(key, {})
        weight = choice.get('weight_pct', 0)
        method.update(label=label, basis=basis, selected=weight > 0, weight_pct=weight,
                      rationale=choice.get('rationale'))
        if method['selected']:
            if method.get('blocker'):
                selected_blockers[key] = method['blocker']
            elif Decimal(method['central']) <= 0:
                selected_blockers[key] = 'A positive central estimate is required for weighting.'
            else:
                selected[key] = method

    indication = None
    if selected and not selected_blockers:
        with localcontext() as context:
            context.prec = 40
            indication = str(sum(Decimal(row['central']) * row['weight_pct'] / 100 for row in selected.values()))
    close = close or {}
    close_date = close.get('trading_date') or close.get('date')
    reverse = model.get('reverse_dcf') or {'blocker': model.get('blocker', 'Reverse DCF is unavailable.')}
    return {
        'claim_type': 'Analyst Estimate',
        'currency': 'USD',
        'methods': methods,
        'reference_close': {'value': close['close'], 'date': close_date} if close_date and 'close' in close else None,
        'weighted_indication': indication,
        'status': 'pending_policy' if not policy else 'blocked' if selected_blockers else 'pending_analyst_review',
        'selected_method_blockers': selected_blockers,
        'reverse_dcf': {**reverse, 'selected': False, 'weight_pct': 0, 'rationale': 'Market expectations diagnostic.'},
    }


def render(summary):
    lines = [
        '### Valuation summary',
        '',
        'Analyst estimates in USD per share. Endpoints reflect each method’s scenario or peer basis.',
        '',
        '| Method | Low | Central | High | Weight |',
        '|---|---:|---:|---:|---:|',
    ]
    notes = []
    for key, method in summary['methods'].items():
        label = method['label']
        weight = method['weight_pct']
        if blocker := method.get('blocker'):
            lines.append(f'| {label} | — | — | — | {weight}% |')
            notes.append(f'- {label} is unavailable. {blocker}')
        else:
            low, central, high = (f'{Decimal(method[point]):,.2f}' for point in ('low', 'central', 'high'))
            lines.append(f'| {label} | {low} | {central} | {high} | {weight}% |')
            date = f" ({method['basis_date']})" if method.get('basis_date') else ''
            notes.append(f"- {label}{date} uses {method['basis'].lower()}.")
        if method.get('rationale'):
            notes.append(f'- The Analyst Research Packet records the {label} weighting rationale.')
        if key in summary['selected_method_blockers'] and not method.get('blocker'):
            notes.append(f"- {label} cannot be weighted. {summary['selected_method_blockers'][key]}")
    notes.append('- Reverse DCF is a market expectations diagnostic with a 0% weight.')
    if summary['status'] == 'blocked':
        notes.append('- Resolve the selected methodology blockers to calculate a weighted indication.')
    elif summary['status'] == 'pending_policy':
        notes.append('- Supply analyst methodology weights to calculate a weighted indication.')
    else:
        value = Decimal(summary['weighted_indication'])
        notes.append(f'- Weighted indication is USD {value:,.2f} per share and pending analyst review.')
    return [*lines, '', *notes]
