"""Create an offline research packet and a working sign-off for a fictional issuer."""
import argparse
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from integrated_desk.dashboard import market_metrics
from integrated_desk.operating_model import compute
from integrated_desk.publication import prepare, publish
from integrated_desk.research_packet import PACKET_NAME, load_object
from integrated_desk.storage import digest, put
from integrated_desk.valuation_summary import compute as summarize


def create_demo(output):
    accession = 'DEMO-2025-ANNUAL'
    report_date = '2026-02-17'
    close = {'close': '185', 'trading_date': '2026-02-13', 'source': 'Synthetic price series'}
    concepts = {}
    for metric, current, prior, unit in (
        ('revenue', 1_000_000_000, 920_000_000, 'USD'),
        ('operating_income', 192_000_000, 161_000_000, 'USD'),
        ('net_income', 138_000_000, 118_000_000, 'USD'),
        ('operating_cash_flow', 154_000_000, 142_000_000, 'USD'),
        ('capex', 50_000_000, 46_000_000, 'USD'),
        ('diluted_eps', '13.80', '11.80', 'USD/shares'),
    ):
        concepts[metric] = {
            period: {'start': f'{year}-01-01', 'end': f'{year}-12-31', 'val': value,
                     'form': '10-K', 'accn': accession, 'filed': '2026-02-10', 'unit': unit, 'tag': metric}
            for period, year, value in (('current', 2025, current), ('prior', 2024, prior))
        }
    facts = {'mode': 'annual', 'concepts': concepts,
             'current_period': {'start': '2025-01-01', 'end': '2025-12-31'}}
    assumptions = load_object(Path(__file__).with_name('forecast_assumptions.json'))
    model = compute(facts, assumptions, close)
    policy = {'dcf': {'weight_pct': 100, 'rationale': 'Cash flow scenarios capture the planned reinvestment.'}}
    scenarios = {key: value['forecast'] for key, value in model['scenarios'].items()}
    prices = {'basis': 'Illustrative closing prices', 'provider': 'Synthetic price series',
              'prices': [{'date': day, 'close': price} for day, price in (
                  ('2025-08-15', '156'), ('2025-09-15', '166'), ('2025-10-15', '161'),
                  ('2025-11-14', '175'), ('2025-12-15', '170'), ('2026-01-15', '182'),
                  ('2026-02-13', close['close']))]}
    prices['benchmark'] = {'name': 'S&P 500 (synthetic)', 'provider': 'Synthetic index series',
                           'prices': [{'date': bar['date'], 'close': level}
                                      for bar, level in zip(prices['prices'],
                                          ('6100', '6190', '6160', '6325', '6420', '6500', '6575'), strict=True)]}
    peers = {'DEMO-A': {'close': {**close, 'close': '160'}, 'multiple': '16',
                       'eps': {'val': '10', 'end': '2025-12-31', 'accn': 'DEMO-A-2025-ANNUAL'}},
             'DEMO-B': {'close': {**close, 'close': '144'}, 'multiple': '18',
                        'eps': {'val': '8', 'end': '2025-12-31', 'accn': 'DEMO-B-2025-ANNUAL'}}}
    candidates = {ticker: {'profile': {'industry': 'Enterprise software'},
                           'shared_business_lines': ['Workflow applications'], 'score': score}
                  for ticker, score in zip(peers, (83, 76), strict=True)}
    peer_multiple = sum(Decimal(record['multiple']) for record in peers.values()) / len(peers)
    comparable_values = {'downside': str(Decimal(concepts['diluted_eps']['prior']['val']) * peer_multiple),
                         'base': str(Decimal(concepts['diluted_eps']['current']['val']) * peer_multiple),
                         'assumptions': {'peers': peers}}
    packet = {
        # The demonstration uses the supported saved-packet format. It bypasses live collection.
        'schema_version': 1,
        'company_profile': {'name': 'Fictional Software Co.', 'ticker': 'DEMO', 'as_of': report_date},
        'historical_financials': facts,
        'market_data': {'dated_close': close, 'stock_history': prices,
                        'dashboard_metrics': market_metrics('DEMO', close, prices)},
        'assumptions': {'operating_model': model['assumptions']},
        'forecasts': {'operating_forecast': {'scenarios': scenarios}},
        'valuation': {'summary': summarize({'operating_model': model,
                                            'decision_valuations': {'market_comparables': comparable_values}}, policy, close),
                      'dcf': {key: value['dcf'] for key, value in model['scenarios'].items()},
                      'methods': {'market_comparables': {'peer_observations': peers}},
                      'reverse_dcf': model['reverse_dcf'],
                      'wacc_terminal_growth_sensitivity': model['wacc_terminal_growth_sensitivity']},
        'analyst_guardrails': {'decision_status': 'eligible_for_human_review', 'publication_review': {
            'automated_status': 'passed', 'semantic_review_completed': True,
            'review_queue': {'worksheet_reconciliation': {'status': 'passed'}, 'items': [{
                'id': 'renewal_risk', 'severity': 'review', 'message': 'Test whether renewal demand supports base-case growth.',
            }]},
            'peer_selection': {'subject': {'sector': 'Technology', 'industry': 'Enterprise software',
                                           'business_lines': ['Subscription workflow software']},
                               'selected': list(peers), 'candidates': candidates},
        }},
        'evidence': [],
    }
    root = output / f'DEMO_{report_date}_{uuid4().hex[:10]}'
    root.mkdir(parents=True)
    report = root / 'final_report.md'
    report.write_text('# Offline demonstration\n\nFictional company, financial results, prices, and review findings.\n',
                      encoding='utf-8')
    put(root / PACKET_NAME, packet)
    put(root / 'manifest.json', {'ticker': 'DEMO', 'status': 'completed', 'final_sha256': digest(report),
                                 'artifacts': {PACKET_NAME: digest(root / PACKET_NAME)}})
    review_path, _ = prepare(root)
    decision = load_object(review_path)
    quote = 'Customers expanded their subscriptions at renewal.'
    decision.update(
        approved_on=report_date, analyst_name='Casey Morgan (fictional)', analyst_email='analyst@example.test',
        produced_on=report_date, rating='Hold', target_price_usd='200', horizon_months=12,
        company_overview='Fictional issuer for the offline demo. Financials, prices, and quotations are illustrative.',
        investment_thesis=['Subscription renewals support revenue growth and operating leverage.'],
        risks=['Slower seat expansion would put pressure on cash flow and margins.'],
        assumptions_rationale='The base case assumes continued renewals and steady reinvestment.',
        valuation_rationale='The scenario range frames the downside and upside around the illustrative target.',
        earnings_call_quotes=[{'quote': quote, 'transcript_excerpt': f'During the quarter, usage remained stable. {quote}',
                               'speaker': 'Jordan Rivera, fictional CEO', 'call_date': '2026-02-10',
                               'source_url': 'https://example.test/demo-transcript', 'locator': 'Prepared remarks'}],
        dispositions={'renewal_risk': {'status': 'accepted_with_rationale',
                                       'rationale': 'The bear case tests lower revenue growth and operating margin.'}},
    )
    put(review_path, decision)
    return root, decision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('runs/demo'))
    parser.add_argument('--publish', action='store_true', help='Render the prefilled fictional example.')
    args = parser.parse_args()
    root, decision = create_demo(args.output)
    print(f'Demo run: {root}')
    if args.publish:
        print(f'Published example: {publish(root, {**decision, "approved": True})}')


if __name__ == '__main__':
    main()
