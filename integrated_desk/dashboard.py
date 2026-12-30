"""Derive report dashboard metrics from one run's frozen evidence."""
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext

from .enterprise_comps import annual_share_basis, issuer_basis, load_xbrl, net_claims
from .market_history import valid_price
from .operating_model import json_values
from .valuation import annual_fact, evidence


LABELS = {
    'exchange': 'Exchange', 'market_cap': 'Market cap', 'enterprise_value': 'Enterprise value',
    'price_range': '52-week range', 'pe': 'Trailing P/E', 'forward_pe': 'Forward P/E',
    'price_book': 'P/Book', 'net_debt_equity': 'Net debt / equity',
    'ev_revenue': 'EV / Revenue', 'ev_ebitda': 'EV / EBITDA',
}
INPUT_ERRORS = (OSError, ValueError, KeyError, TypeError, InvalidOperation)


def metric(value, unit, as_of, basis, sources, *, claim_type='Calculated Metric', inputs=None):
    return {'value': value, 'unit': unit, 'as_of': as_of, 'basis': basis, 'claim_type': claim_type,
            'sources': sources, 'inputs': inputs or {}}


def market_metrics(ticker, close, history):
    session = close.get('trading_date') or close.get('date')
    result = {}
    history_source = {'source': history.get('provider'), 'url': history.get('source_url'),
                      'artifact': 'inputs/stock_history.json'}
    reconciled = (session and history.get('ticker') == ticker and not history.get('blocker')
                  and history.get('reference_reconciliation', {}).get('date') == session)
    if reconciled and history.get('exchange') and history.get('retrieved_on'):
        result['exchange'] = metric(history['exchange'], 'exchange', history['retrieved_on'],
                                    'Listing reported by the history provider at retrieval.', [history_source],
                                    claim_type='Reported Fact')
    else:
        result['exchange'] = {'blocker': 'No exchange was identified in the reconciled history.'}
    coverage = history.get('range_coverage', {})
    if reconciled and coverage and not coverage.get('blocker'):
        bars = history['prices']
        low = min(bars, key=lambda row: Decimal(row['low']))
        high = max(bars, key=lambda row: Decimal(row['high']))
        result['price_range'] = metric(
            {'low': low['low'], 'high': high['high']}, 'USD/share', session,
            'Minimum intraday low and maximum intraday high across the regular-session window. Split-adjusted prices.',
            [history_source], inputs={'start': history['requested_start'], 'end': session, 'coverage': coverage,
                                      'low_date': low['date'], 'high_date': high['date']})
    else:
        result['price_range'] = {'blocker': history.get('blocker') or coverage.get('blocker')
                                 or 'Complete reconciled intraday high and low history is unavailable.'}
    return result


def filing_sources(rows):
    return [{**row, 'source': 'SEC EDGAR', 'url': row.get('filing_url')} for row in rows]


def issuer_metrics(team, ticker, facts, close, profile, forward_eps=None):
    result = {}
    keys = ('market_cap', 'enterprise_value', 'pe', 'forward_pe', 'price_book', 'net_debt_equity',
            'ev_revenue', 'ev_ebitda')
    session = close.get('trading_date') or close.get('date')
    try:
        market_day = date.fromisoformat(session)
        if close.get('ticker') != ticker:
            raise ValueError('A dated reference close for the researched ticker is required.')
        price = valid_price(close.get('close'))
    except (TypeError, ValueError, InvalidOperation):
        return dict.fromkeys(keys, {'blocker': 'A valid dated reference close for the researched ticker is required.'})
    market_source = {'source': close.get('source'), 'url': close.get('source_url'),
                     'artifact': 'inputs/closing_price.json', 'value': str(price), 'date': session}
    if forward_eps:
        earnings = valid_price(forward_eps['value'])
        result['forward_pe'] = metric(
            price / earnings, 'multiple', session, 'Reference close divided by I/B/E/S FY1 mean EPS.',
            [market_source, {'source': forward_eps['source'], 'url': forward_eps['source_url']}],
            inputs={'expected_eps': earnings, 'period_end': forward_eps['period_end'],
                    'estimate_date': forward_eps['observed_on'], 'analyst_count': forward_eps['analysts']})
    else:
        result['forward_pe'] = {'blocker': 'A dated, positive FY1 consensus EPS estimate is unavailable.'}
    try:
        eps = annual_fact(facts, 'diluted_eps', 'current', 'USD/shares')
        if (not eps or date.fromisoformat(eps['filed']) >= market_day
                or not 0 <= (market_day - date.fromisoformat(eps['end'])).days <= 400):
            raise ValueError('A matched annual EPS fact filed before the reference session is required.')
        earnings = valid_price(eps['val'])
        result['pe'] = metric(price / earnings, 'multiple', session, 'Reference close divided by filed annual diluted EPS.',
                              [market_source, *filing_sources([evidence(eps)])],
                              inputs={'close': price, 'diluted_eps': earnings, 'period_end': eps['end']})
    except INPUT_ERRORS:
        result['pe'] = {'blocker': 'A positive annual diluted EPS fact filed before the reference session is required.'}
    try:
        listed_symbols = profile.get('listed_symbols', [])
        if len(listed_symbols) != 1 or listed_symbols[0] != ticker.replace('.', '-'):
            raise ValueError('A single SEC-listed symbol for the issuer must be confirmed before using the filed share count.')
        raw = load_xbrl(team / 'companyfacts_raw.json')
        share_basis = annual_share_basis(facts, raw, market_day, profile)
        shares = share_basis[2]
        dated_shares = close.get('shares_outstanding')
        share_count = valid_price(dated_shares) if dated_shares is not None else Decimal(str(shares['val']))
        cap = price * share_count
        cap_basis = ('Reference close times the same-session shares outstanding from the market data provider.'
                     if dated_shares is not None else
                     'Reference close times fiscal-year-end common shares outstanding. Share changes since year-end are excluded.')
        result['market_cap'] = metric(cap, 'USD', session,
                                      cap_basis, [market_source] if dated_shares is not None else
                                      [market_source, *filing_sources([evidence(shares)])],
                                      inputs={'close': price, 'shares_outstanding': share_count,
                                              'period_end': session if dated_shares is not None else shares['end']})
        if not str(profile.get('sic', '')).isdecimal():
            raise ValueError('The SEC industry classification is required for the operating-company EV bridge.')
        bridge = issuer_basis(facts, raw, market_day, profile, share_basis=share_basis)
        ev = cap + net_claims(bridge)
        if ev <= 0:
            raise ValueError('The annual filing bridge yields nonpositive enterprise value.')
    except INPUT_ERRORS as error:
        blocker = {'blocker': str(error)}
        for key in ('market_cap', 'enterprise_value', 'price_book', 'net_debt_equity', 'ev_revenue', 'ev_ebitda'):
            result.setdefault(key, blocker)
        return result

    bridge_sources = bridge['sources']
    ev_sources = [*result['market_cap']['sources'], *filing_sources([
        row for key in ('debt', 'cash', 'preferred_stock', 'minority_interest') for row in bridge_sources[key]
    ])]
    ev_inputs = {'market_cap': cap, **{key: bridge[key] for key in (
        'period_end', 'debt', 'cash_and_short_term_investments', 'preferred_and_minority_interests')}}
    result['enterprise_value'] = metric(
        ev, 'USD', session,
        'Market cap plus filed debt and disclosed preferred and minority interests, less cash and short-term investments. Untagged bridge items are excluded.',
        ev_sources, inputs=ev_inputs)
    equity = facts.get('concepts', {}).get('equity', {}).get('current', {})
    try:
        if (equity.get('end') != bridge['period_end'] or equity.get('unit') != 'USD'
                or equity.get('accn') != shares.get('accn') or equity.get('start')
                or date.fromisoformat(equity['filed']) >= market_day):
            raise ValueError('Book equity must match the annual balance-sheet bridge.')
        book = valid_price(equity['val'])
        equity_sources = filing_sources([evidence(equity)])
        net_debt = Decimal(bridge['debt']) - Decimal(bridge['cash_and_short_term_investments'])
        result['price_book'] = metric(cap / book, 'multiple', session, 'Market cap divided by filed common book equity.',
                                      [*result['market_cap']['sources'], *equity_sources],
                                      inputs={'book_equity': book, 'period_end': equity['end']})
        result['net_debt_equity'] = metric(
            net_debt / book, 'percent', session, 'Filed debt less cash and short-term investments, divided by filed equity.',
            [*filing_sources([*bridge_sources['debt'], *bridge_sources['cash']]), *equity_sources],
            inputs={'net_debt': net_debt, 'book_equity': book, 'period_end': equity['end']})
    except INPUT_ERRORS:
        for key in ('price_book', 'net_debt_equity'):
            result[key] = {'blocker': 'Positive book equity from the annual balance-sheet bridge is required.'}
    result['ev_revenue'] = metric(ev / bridge['revenue'], 'multiple', session,
                                  'Enterprise value divided by filed annual revenue.',
                                  [*ev_sources, *filing_sources(bridge_sources['revenue'])],
                                  inputs={'enterprise_value': ev, 'revenue': bridge['revenue'], 'period_end': bridge['period_end']})
    if 'ebitda' in bridge:
        result['ev_ebitda'] = metric(ev / bridge['ebitda'], 'multiple', session,
                                     'Enterprise value divided by annual operating income plus matched D&A.',
                                     [*ev_sources, *filing_sources(bridge_sources['ebitda'])],
                                     inputs={'enterprise_value': ev, 'ebitda': bridge['ebitda'],
                                             'period_end': bridge['period_end']})
    else:
        result['ev_ebitda'] = {'blocker': bridge['ebitda_blocker']}
    return result


def build(team, ticker, facts, close, history, profile, forward_eps=None):
    with localcontext() as context:
        context.prec = 34
        return json_values({**market_metrics(ticker, close, history),
                            **issuer_metrics(team, ticker, facts, close, profile, forward_eps)})
