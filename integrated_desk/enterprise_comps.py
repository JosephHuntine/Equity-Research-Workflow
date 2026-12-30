"""Estimate EV trading multiples from annual SEC filings and dated closes."""
from datetime import date
import json
from decimal import Decimal, InvalidOperation, localcontext
from statistics import median

from .annual_evidence import AnnualEvidence, reported_value, total
from .operating_model import json_values
from .valuation import annual_fact, evidence, peer_observation


METHODS = {'ev_revenue': ('EV / revenue', 'revenue'), 'ev_ebitda': ('EV / EBITDA', 'ebitda')}
MAX_FISCAL_END_GAP = 183


def annual_share_basis(facts, raw, trading_date, profile):
    revenue = annual_fact(facts, 'revenue', 'current', 'USD')
    if not revenue or not revenue.get('filed'):
        raise ValueError('A matched annual USD revenue fact and filing date are required.')
    if date.fromisoformat(revenue['filed']) >= trading_date or not 0 <= (
            trading_date - date.fromisoformat(revenue['end'])).days <= 400:
        raise ValueError('The selected annual filing must predate the close and cover a year end within 400 days.')
    if len(profile.get('listed_symbols', [])) > 1:
        raise ValueError('Multiple SEC-listed symbols share this issuer. Review share-class prices and counts separately.')

    annual = AnnualEvidence(raw, revenue['accn'], int(facts['cik']), revenue['start'], revenue['end'])
    share_row = annual.find(('CommonStockSharesOutstanding',), 'shares')
    if reported_value(share_row) <= 0:
        raise ValueError('The reported share count must be positive.')
    return annual, revenue, share_row


def issuer_basis(facts, raw, trading_date, profile, *, share_basis=None):
    sic = str(profile.get('sic') or '')
    if sic.isdecimal() and 6000 <= int(sic) < 6800:
        raise ValueError('This EV bridge is for operating companies. Financial firms and REITs require a sector-specific basis.')
    annual, revenue, share_row = (share_basis if share_basis is not None
                                  else annual_share_basis(facts, raw, trading_date, profile))
    exact = annual.find
    debt_rows = annual.debt_rows()

    if combined_cash := exact(('CashCashEquivalentsAndShortTermInvestments',), required=False):
        cash_rows = [combined_cash]
    else:
        cash_rows = [exact(('CashAndCashEquivalentsAtCarryingValue',))]
        if short_investments := exact(('ShortTermInvestments',), required=False):
            cash_rows.append(short_investments)

    preferred = exact(('PreferredStockCarryingValue', 'PreferredStockValue'), required=False)
    minority = exact(('MinorityInterest',), required=False)
    other_claims = [row for row in (preferred, minority) if row is not None]
    shares, sales = reported_value(share_row), reported_value(revenue)
    if shares <= 0 or sales <= 0 or any(reported_value(row) < 0 for row in debt_rows + cash_rows + other_claims):
        raise ValueError('The reported share count, revenue, or bridge input failed its sign check.')

    basis = {
        'period_end': revenue['end'], 'revenue': sales, 'shares_outstanding': shares,
        'debt': total(debt_rows), 'cash_and_short_term_investments': total(cash_rows),
        'preferred_and_minority_interests': total(other_claims),
        'sources': {
            'revenue': [evidence(revenue)], 'shares_outstanding': [evidence(share_row)],
            'debt': [evidence(row) for row in debt_rows], 'cash': [evidence(row) for row in cash_rows],
            'preferred_stock': [evidence(preferred)] if preferred else [],
            'minority_interest': [evidence(minority)] if minority else [],
        },
        'bridge_limits': 'Uses reported items at the annual fiscal year end. Untagged bridge items and later share changes require analyst review.',
    }
    try:
        ebit = annual_fact(facts, 'operating_income', 'current', 'USD')
        if not ebit or ebit['accn'] != revenue['accn']:
            raise ValueError('Operating income must match the annual revenue accession.')
        if combined_da := exact(('DepreciationDepletionAndAmortization',), duration=True, required=False):
            da_rows = [combined_da]
        else:
            da_rows = [exact(('Depreciation',), duration=True),
                       exact(('AmortizationOfIntangibleAssets',), duration=True)]
        ebitda = reported_value(ebit) + total(da_rows)
        if ebitda <= 0 or any(reported_value(row) < 0 for row in da_rows):
            raise ValueError('EBITDA must be positive and disclosed D&A components must be nonnegative.')
        basis['ebitda'] = ebitda
        basis['sources']['ebitda'] = [evidence(ebit), *(evidence(row) for row in da_rows)]
    except (ValueError, KeyError) as error:
        basis['ebitda_blocker'] = str(error)
    return basis


def net_claims(basis):
    return basis['debt'] + basis['preferred_and_minority_interests'] - basis['cash_and_short_term_investments']


def compute(team, subject_facts, peers, closes, selection, subject_close):
    """Build two independent relative-valuation ranges without a target weighting."""
    if subject_facts.get('mode', 'annual') != 'annual':
        return {'blocker': 'Enterprise multiples require an annual financial basis.'}
    selected = selection.get('selected', [])
    if len(selected) != 2 or len(set(selected)) != 2 or set(closes) != set(selected):
        return {'blocker': 'Enterprise multiples require two selected peers with sealed closing prices.'}

    sessions = {closes[ticker].get('trading_date') for ticker in selected}
    if len(sessions) != 1 or None in sessions:
        return {'blocker': 'The peer prices must come from the same regular session.'}
    session = next(iter(sessions))
    subject_day = (subject_close or {}).get('trading_date') or (subject_close or {}).get('date')
    if subject_day and subject_day != session:
        return {'blocker': 'The subject close and peer closes use different market sessions.'}

    try:
        trading_date = date.fromisoformat(session)
        raw = load_xbrl(team / 'companyfacts_raw.json')
        with localcontext() as context:
            context.prec = 34
            subject = issuer_basis(subject_facts, raw, trading_date, selection.get('subject', {}))
            observations, effective_ciks, failures = {}, set(), {}
            for ticker in selected:
                try:
                    peer = peers.get(ticker, {})
                    facts, receipt = peer.get('facts', {}), closes[ticker]
                    if peer_observation(ticker, facts, receipt) is None:
                        raise ValueError('Positive reported annual EPS and a supported unadjusted close are required.')
                    cik = int(facts['cik'])
                    if cik == int(subject_facts['cik']) or cik in effective_ciks:
                        raise ValueError('The peer must represent a distinct issuer.')
                    effective_ciks.add(cik)
                    profile = selection.get('candidates', {}).get(ticker, {}).get('profile', {})
                    raw_peer = load_xbrl(team / f"peer_{cik:010d}_companyfacts_raw.json")
                    basis = issuer_basis(facts, raw_peer, trading_date, profile)
                    year_end_gap = abs((date.fromisoformat(basis['period_end']) -
                                        date.fromisoformat(subject['period_end'])).days)
                    if year_end_gap > MAX_FISCAL_END_GAP:
                        raise ValueError('Fiscal year end differs from the subject by more than 183 days.')
                    market_cap = Decimal(str(receipt['close'])) * basis['shares_outstanding']
                    ev = market_cap + net_claims(basis)
                    if ev <= 0:
                        raise ValueError('The filing-backed bridge yields nonpositive enterprise value.')
                    observations[ticker] = {'close': receipt, 'market_cap_proxy': market_cap,
                                            'enterprise_value': ev, 'basis': basis}
                except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as error:
                    failures[ticker] = str(error)
            methods = {key: implied_range(denominator, subject, observations, failures)
                       for key, (_, denominator) in METHODS.items()}
            return json_values({'currency': 'USD', 'trading_date': session, 'subject_basis': subject,
                                'peers': observations, 'peer_blockers': failures, 'methods': methods})
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as error:
        return {'blocker': str(error)}


def load_xbrl(path):
    if not path.is_file():
        raise ValueError(f'Saved SEC XBRL is missing: {path.name}.')
    return json.loads(path.read_bytes())


def implied_range(denominator, subject, observations, failures):
    if failures:
        return {'blocker': 'Both selected peers need a supported EV bridge.'}
    if not subject.get(denominator):
        return {'blocker': subject.get(f'{denominator}_blocker', f'Missing subject {denominator}.')}
    multiples = {}
    for ticker, peer in observations.items():
        basis = peer['basis']
        if not basis.get(denominator):
            reason = basis.get(f'{denominator}_blocker', f'Missing {denominator}.')
            return {'blocker': f'{ticker}: {reason}'}
        multiples[ticker] = peer['enterprise_value'] / basis[denominator]
    values = list(multiples.values())
    range_points = {'low': min(values), 'median': median(values), 'high': max(values)}
    return {
        'peer_multiples': multiples, 'subject_denominator': subject[denominator],
        'range': {
            key: {'multiple': multiple, 'enterprise_value': multiple * subject[denominator],
                  'equity_value': multiple * subject[denominator] - net_claims(subject),
                  'implied_price': (multiple * subject[denominator] - net_claims(subject)) / subject['shares_outstanding']}
            for key, multiple in range_points.items()
        },
    }


def render(data):
    lines = ['### Enterprise-value trading comparables', '']
    if blocker := data.get('blocker'):
        return [*lines, blocker]
    lines += [
        f"Prices use the {data['trading_date']} close. Share counts and financial inputs come from the annual filings.",
        'The low, median, and high values apply the observed peer multiples to the subject’s reported annual denominators.',
        '',
        '| Method | Low (USD/share) | Median (USD/share) | High (USD/share) |',
        '|---|---:|---:|---:|',
    ]
    notes = []
    for key, (label, _) in METHODS.items():
        method = data['methods'][key]
        if blocker := method.get('blocker'):
            notes.append(f'- {label} unavailable. {blocker}')
            continue
        prices = [f"{Decimal(method['range'][point]['implied_price']):,.2f}" for point in ('low', 'median', 'high')]
        lines.append(f"| {label} | {' | '.join(prices)} |")
        if any(Decimal(method['range'][point]['implied_price']) <= 0 for point in ('low', 'median', 'high')):
            notes.append(f'- {label} produces a nonpositive equity residual at one or more points. These points require review.')
    notes += [f'- {ticker}: {reason}' for ticker, reason in data['peer_blockers'].items()]
    return [*lines, '', *notes, '', 'These ranges are relative valuation estimates with analyst sign-off pending.']
