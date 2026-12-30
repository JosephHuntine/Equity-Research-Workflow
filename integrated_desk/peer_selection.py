"""Rank industry peers and require price and filing evidence before selection."""
from datetime import datetime, timezone
import math
import re

import requests

from closing_price import PriceDataError, read_us_close
from equity_desk import DATA, extract_facts, resolve
from .valuation import peer_observation
from .storage import put

WEIGHTS = {'business_lines': 35, 'size': 24, 'end_markets': 12, 'industry': 8,
           'operating_margin': 8, 'customers': 7, 'geography': 4, 'regulation': 2}
MIN_DESCRIPTION_OVERLAP = .15
PRIMARY_COHORT_LIMIT = 12
ADJACENT_COHORT_LIMIT = 4
PROFILE_FIELDS = ('industry', 'industryKey', 'sector', 'marketCap', 'currency', 'country',
                  'operatingMargins', 'longBusinessSummary')
STOP_WORDS = set('about also and are business company corporate for from has have its operates operates offers provides products services sells that the their through was were which with worldwide'.split())
BUSINESS_LINES = {
    'cloud infrastructure': (
        r'\b(?:cloud computing|cloud infrastructure|cloud-platform infrastructure|infrastructure as a service|'
        r'server products and cloud services|cloud and AI consumption-based services|intelligent cloud|'
        r'web services|google cloud|'
        r'cloud[- ]based (?:compute|infrastructure)|compute, storage, (?:and )?(?:database|networking))\b',
        ('software-infrastructure', 'internet-content-information', 'internet-retail'),
    ),
    'enterprise applications': (
        r'\b(?:enterprise resource planning|customer relationship management|business solution applications|'
        r'ERP|CRM|human capital management|productivity software|productivity and business processes|collaboration software)\b',
        ('software-application',),
    ),
    'consumer devices': (
        r'\b(?:smartphones?|personal computers?|tablets?|wearable devices?|consumer electronics|PC accessories)\b',
        ('consumer-electronics', 'computer-hardware'),
    ),
    'digital advertising': (
        r'\b(?:search advertising|online advertising|digital advertising|advertising platforms?|'
        r'advertising network)\b',
        ('internet-content-information', 'advertising-agencies'),
    ),
    'video games': (
        r'\b(?:video games?|gaming consoles?|cloud gaming|gaming and entertainment consoles)\b',
        ('electronic-gaming-multimedia',),
    ),
    'online retail': (
        r'\b(?:online (?:retail|stores?|marketplace)|e-commerce marketplace)\b',
        ('internet-retail',),
    ),
    'cybersecurity products': (
        r'\b(?:endpoint security|network security|identity and access management|cybersecurity software)\b',
        ('software-infrastructure',),
    ),
    'semiconductor products': (
        r'\b(?:manufactures? semiconductors?|semiconductor devices|integrated circuits|'
        r'graphics processing units)\b',
        ('semiconductors',),
    ),
    'medical devices': (
        r'\b(?:medical devices?|surgical instruments|implantable devices)\b',
        ('medical-devices',),
    ),
    'commercial banking': (
        r'\b(?:commercial banking|business banking|commercial loans?|commercial lending)\b',
        ('banks-diversified', 'banks-regional'),
    ),
}
CUSTOMERS = {
    'consumer': r'\b(?:consumers?|households?|individuals?|retail customers?)\b',
    'enterprise': r'\b(?:enterprises?|corporations?|business customers|commercial customers)\b',
    'government': r'\b(?:governments?|public sector|municipalities|federal agencies)\b',
    'intermediaries': r'\b(?:distributors?|resellers?|wholesalers?|dealers?)\b',
    'manufacturers': r'\b(?:manufacturers?|original equipment manufacturers|OEMs?)\b',
}
REGULATION = {
    'banking': r'\b(?:Basel|Federal Reserve|FDIC|deposit insurance)\b',
    'health': r'\b(?:FDA|EMA|Medicare|Medicaid|clinical approvals?)\b',
    'utilities': r'\b(?:FERC|rate cases?|public utility commission|regulated utility)\b',
    'export': r'\b(?:export controls?|trade sanctions?|export licenses?)\b',
    'privacy': r'\b(?:GDPR|CCPA|data protection laws?|privacy regulations?)\b',
    'environment': r'\b(?:EPA|environmental permits?|emissions regulations?)\b',
}
REGIONS = {
    'North America': r'\b(?:United States|U\.S\.|North America|Canada|Mexico)\b',
    'Europe': r'\b(?:Europe|European Union|United Kingdom)\b',
    'Asia-Pacific': r'\b(?:Asia|Asia-Pacific|China|Japan|India|Australia|Pacific Rim)\b',
    'Latin America': r'\b(?:Latin America|South America|Brazil)\b',
    'Middle East and Africa': r'\b(?:Middle East|Africa)\b',
}


def finite(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def tags(text, patterns):
    return {name for name, pattern in patterns.items() if re.search(pattern, text, re.I)}


def overlap(left, right):
    return len(left & right) / len(left | right) if left and right else None


def terms(text):
    return set(re.findall(r'[a-z][a-z-]{3,}', text.lower())) - STOP_WORDS


def profile_summary(profile, submission):
    summary = profile.get('longBusinessSummary') or ''
    data = {field: profile.get(field) for field in PROFILE_FIELDS}
    for field in ('marketCap', 'operatingMargins'):
        data[field] = finite(data[field])
    data.update({
        'sic': submission.get('sic'), 'sic_description': submission.get('sicDescription'),
        'business_lines': sorted(name for name, (pattern, _) in BUSINESS_LINES.items() if re.search(pattern, summary, re.I)),
        'customer_groups': sorted(tags(summary, CUSTOMERS)),
        'regions_mentioned': sorted(tags(summary, REGIONS)),
        'regulatory_topics': sorted(tags(summary, REGULATION)),
    })
    return data


def compare(subject, candidate, *, in_industry_cohort):
    same_sic = bool(subject['sic'] and subject['sic'] == candidate['sic'])
    industry = bool(in_industry_cohort or (subject['industryKey']
                    and subject['industryKey'] == candidate['industryKey']))
    left_lines, right_lines = (set(profile['business_lines']) for profile in (subject, candidate))
    shared = left_lines & right_lines
    left_text, right_text = (profile.get('longBusinessSummary') or '' for profile in (subject, candidate))
    description = overlap(terms(left_text), terms(right_text))
    # Reserve the description fallback for profiles with incomplete business-line coverage.
    fallback = ((industry or same_sic) and not (left_lines and right_lines)
                and description is not None and description >= MIN_DESCRIPTION_OVERLAP)
    if not (shared or fallback):
        return None
    line_similarity = (.6 * len(shared) / min(len(left_lines), len(right_lines))
                       + .4 * len(shared) / len(left_lines)) if shared else None

    size = None
    caps = (subject['marketCap'], candidate['marketCap'])
    if subject['currency'] and subject['currency'] == candidate['currency'] and all(
            value is not None and value > 0 for value in caps):
        size = 1 / (1 + abs(math.log2(caps[0]) - math.log2(caps[1])))
    margins = (subject['operatingMargins'], candidate['operatingMargins'])
    margin = max(0, 1 - abs(margins[0] - margins[1]) / .30) if None not in margins else None

    geography = overlap(set(subject['regions_mentioned']), set(candidate['regions_mentioned']))
    if geography is None and subject['country'] and candidate['country']:
        geography = float(subject['country'] == candidate['country'])

    return {
        'industry': 1.0 if industry else .75 if same_sic else 0,
        'business_lines': line_similarity,
        'size': size,
        'end_markets': description,
        'customers': overlap(set(subject['customer_groups']), set(candidate['customer_groups'])),
        'geography': geography,
        'regulation': overlap(set(subject['regulatory_topics']), set(candidate['regulatory_topics'])),
        'operating_margin': margin,
    }


class SavedMarket:
    def __init__(self, data):
        self.data = data
        self.name = 'WRDS Compustat'
        self.url = data.get('source_url')

    def profile(self, symbol):
        return self.data.get('profiles', {}).get(symbol, {})

    def cohort(self, industry_key, ticker):
        return self.data.get('cohorts', {}).get(industry_key, [])

    def close(self, symbol, cutoff):
        try:
            return self.data['receipts'][symbol]
        except KeyError:
            raise PriceDataError('WRDS has no eligible close for this peer.') from None


def parse_override(ticker, symbols, rationale):
    from .pipeline import TICKER

    if not isinstance(symbols, str) or not isinstance(rationale, str):
        raise ValueError('Enter two override tickers and a peer selection rationale.')
    symbols = symbols.upper().replace('.', '-').replace(',', ' ').split()
    rationale = ' '.join(rationale.split())
    if (len(symbols) != 2 or len(set(symbols)) != 2 or ticker.upper().replace('.', '-') in symbols
            or any(not TICKER.fullmatch(symbol) for symbol in symbols) or not 1 <= len(rationale) <= 500):
        raise ValueError('Enter two distinct override tickers and a rationale of up to 500 characters.')
    return {'tickers': symbols, 'rationale': rationale}


def select_peers(root, client, directory, identity, candidates, cutoff, *, market=None, override=None,
                 close_reader=read_us_close):
    """Select two distinct issuers with eligible closes on the same session."""
    ticker = identity['ticker'].upper().replace('.', '-')
    lookup = {row['ticker'].upper().replace('.', '-'): row for row in directory.values()}
    listed_symbols = {}
    for symbol, row in lookup.items():
        listed_symbols.setdefault(int(row['cik_str']), []).append(symbol)
    for symbols in listed_symbols.values():
        symbols.sort()
    issues = []
    provider = getattr(market, 'name', 'Market data')
    if market is None:
        issues.append('Configure WRDS for issuer profiles and automatic peer discovery.')

    def fetch_profile(symbol):
        if market is None:
            return {}
        try:
            return market.profile(symbol)
        except Exception as error:
            issues.append(f'{provider} profile unavailable for {symbol} ({type(error).__name__}).')
            return {}

    def submissions(company):
        try:
            return client.json(f"{DATA}/submissions/CIK{company['cik']}.json")
        except (requests.RequestException, ValueError):
            issues.append(f"SEC industry classification unavailable for {company['ticker']}.")
            return {}

    subject = profile_summary(fetch_profile(ticker), submissions(identity))
    subject['listed_symbols'] = listed_symbols[int(identity['cik'])]
    primary_industry = subject['industryKey']
    industries = dict.fromkeys(key for line in subject['business_lines'] for key in BUSINESS_LINES[line][1])
    if market is not None and not primary_industry:
        issues.append(f'{provider} did not supply an industry identifier for automatic discovery.')
    manual = override['tickers'] if override else [symbol.upper().replace('.', '-') for symbol in candidates]
    sources = {symbol: ['analyst override' if override else 'analyst candidate'] for symbol in manual}
    cohorts = {}
    for industry_key in dict.fromkeys([primary_industry, *industries]):
        if override or not industry_key or market is None:
            continue
        try:
            symbols = [symbol.upper().replace('.', '-') for symbol in market.cohort(industry_key, ticker)]
        except Exception as error:
            issues.append(f'{provider} cohort {industry_key} unavailable ({type(error).__name__}).')
            continue
        limit = PRIMARY_COHORT_LIMIT if industry_key == primary_industry else ADJACENT_COHORT_LIMIT
        listed = list(dict.fromkeys(symbol for symbol in symbols if symbol in lookup and symbol != ticker))[:limit]
        cohorts[industry_key] = listed
        for symbol in listed:
            sources.setdefault(symbol, []).append(f'{provider} industry: {industry_key}')
    records = {}
    for symbol, origins in sources.items():
        entry = {'status': 'rejected', 'origins': origins}
        records[symbol] = entry
        if symbol not in lookup:
            entry['reason'] = 'No matching SEC ticker.'
            continue
        company = resolve({symbol: lookup[symbol]}, symbol)
        entry['cik'] = company['cik']
        if company['cik'] == identity['cik']:
            entry['reason'] = 'Same issuer as the subject.'
            continue
        profile = profile_summary(fetch_profile(symbol), submissions(company))
        profile['listed_symbols'] = listed_symbols[int(company['cik'])]
        entry['profile'] = profile
        shared = sorted(set(subject['business_lines']) & set(profile['business_lines']))
        entry['shared_business_lines'] = shared
        factors = compare(subject, profile, in_industry_cohort=symbol in cohorts.get(primary_industry, []))
        if factors is None:
            if override:
                entry.update(status='ranked', score=None, qualification='Analyst override; automatic fit was not established.')
                continue
            entry['reason'] = 'No shared business line or qualifying industry and business-description match.'
            continue
        score = sum(WEIGHTS[key] * value for key, value in factors.items() if value is not None)
        entry.update(status='ranked', factors=factors, score=round(score, 4),
                     qualification='Shared business lines' if shared else 'Industry and business-description match',
                     evidence_weight=sum(WEIGHTS[key] for key, value in factors.items() if value is not None))

    ranked = [symbol for symbol in records if records[symbol]['status'] == 'ranked']
    if not override:
        ranked.sort(key=lambda symbol: (-records[symbol]['score'], symbol))
    eligible_by_day = {}
    selected = []
    chosen_receipts = {}
    for symbol in ranked:
        entry = records[symbol]
        cik = entry['cik']
        try:
            raw = client.json(f'{DATA}/api/xbrl/companyfacts/CIK{cik}.json')
            facts = extract_facts(raw, cik)
            receipt = close_reader(symbol, cutoff)
            if peer_observation(symbol, facts, receipt) is None:
                raise ValueError('Requires positive annual diluted EPS filed before a dated unadjusted close.')
        except (PriceDataError, requests.RequestException, ValueError) as error:
            reason = ('SEC or market source unavailable.' if isinstance(error, requests.RequestException)
                      else str(error))
            entry.update(status='rejected', reason=reason)
            continue
        day = receipt['trading_date']
        day_candidates = eligible_by_day.setdefault(day, {})
        if cik in day_candidates:
            entry.update(status='rejected', reason='Another share class of the issuer ranks higher.')
            continue
        entry.update(status='eligible', trading_date=day)
        day_candidates[cik] = (symbol, receipt)
        if len(day_candidates) == 2:
            chosen_receipts = dict(day_candidates.values())
            selected = list(chosen_receipts)
            break

    for symbol, entry in records.items():
        if symbol in selected:
            entry.update(status='selected', reason=('Analyst override passed annual EPS and common-session checks.'
                         if override else 'Selected in ranked order after annual EPS and common-session checks.'))
        elif entry['status'] in ('eligible', 'ranked'):
            reason = ('A higher-ranked eligible pair was selected.' if selected else
                      'No second eligible issuer shared the close date.')
            entry.update(status='not_selected', reason=reason)

    put(root / 'inputs/peer_closes.json', chosen_receipts)
    put(root / 'inputs/peer_selection.json', {
        'retrieved_at': datetime.now(timezone.utc).isoformat(), 'subject': subject, 'selected': selected,
        'industry_source': getattr(market, 'url', None),
        'classification_source': 'SEC EDGAR submissions. Each candidate has a CIK.',
        'weights': WEIGHTS, 'candidates': records, 'source_issues': issues,
        'discovery_cohorts': cohorts, 'minimum_fallback_description_overlap': MIN_DESCRIPTION_OVERLAP,
        **({'analyst_override': override} if override else {}),
        'limitations': 'Uses provider company profiles and dated security prices. Geography uses the profile; '
                       'business lines, end markets, customer groups and regulatory topics use business-description text. '
                       'Missing dimensions earn no points and remain null. This is not a point-in-time peer universe.',
        'blocker': None if selected else (
            'The analyst override did not pass the annual EPS, distinct issuer, and common-close checks.'
            if override else 'Fewer than two distinct comparable issuers passed the annual EPS and common-close checks.'),
    })
    return selected
