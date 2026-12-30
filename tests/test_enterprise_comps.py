"""Verify enterprise multiples using synthetic SEC and market evidence."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest

from equity_desk import extract_facts
from integrated_desk import enterprise_comps, worksheet
from integrated_desk.storage import put
from tests.test_equity_desk import annual, fixture


def xbrl(da=4):
    raw = fixture()
    gaap = raw['facts']['us-gaap']
    for tag, unit, value in (
        ('CommonStockSharesOutstanding', 'shares', 10),
        ('CashAndCashEquivalentsAtCarryingValue', 'USD', 10),
        ('DebtLongtermAndShorttermCombinedAmount', 'USD', 30),
    ):
        row = annual(value)
        del row['start']
        gaap[tag] = {'units': {unit: [row]}}
    if da is not None:
        gaap['DepreciationDepletionAndAmortization'] = {'units': {'USD': [annual(da)]}}
    return raw


class EnterpriseComparableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.team = self.root / 'team'
        self.subject_raw = xbrl()
        self.facts = extract_facts(self.subject_raw, '0000000001')
        self.peer_raws = {'AAA': xbrl(), 'BBB': xbrl(12)}
        self.peers = {
            ticker: {'facts': extract_facts(raw, f'{i:010d}')}
            for i, (ticker, raw) in enumerate(self.peer_raws.items(), 2)
        }
        self.closes = {
            ticker: {'ticker': ticker, 'close': str(close), 'adjusted': False, 'price_field': 'Close',
                     'source_url': 'https://example.com/quote', 'trading_date': '2026-03-02'}
            for ticker, close in [('AAA', 50), ('BBB', 80)]
        }
        self.selection = {'selected': ['AAA', 'BBB'], 'subject': {'sic': '1234'},
                          'candidates': {'AAA': {'profile': {'sic': '1234'}}, 'BBB': {'profile': {'sic': '1234'}}}}
        put(self.team / 'companyfacts_raw.json', self.subject_raw)
        put(self.team / 'facts.json', self.facts)
        put(self.team / 'peers.json', self.peers)
        put(self.root / 'inputs/peer_closes.json', self.closes)
        put(self.root / 'inputs/peer_selection.json', self.selection)
        for i, raw in enumerate(self.peer_raws.values(), 2):
            put(self.team / f'peer_{i:010d}_companyfacts_raw.json', raw)

    def calculate(self, *, subject_close=None):
        return enterprise_comps.compute(self.team, self.facts, self.peers, self.closes,
                                        self.selection, subject_close)

    def test_worksheet_reconciles_equity_bridge_and_observed_range(self):
        rules = json.loads((Path(__file__).resolve().parents[1] / 'config' / 'worksheet_rules.json').read_bytes())
        result = worksheet.compute(self.team, rules)
        model = result['enterprise_comparables']
        first = model['peers']['AAA']
        self.assertEqual(Decimal(first['market_cap_proxy']), Decimal(500))
        self.assertEqual(Decimal(first['enterprise_value']), Decimal(520))
        self.assertEqual(first['basis']['sources']['debt'][0]['tag'], 'us-gaap:DebtLongtermAndShorttermCombinedAmount')
        ranges = model['methods']['ev_revenue']['range']
        for point, expected in (('low', 50), ('median', 65), ('high', 80)):
            self.assertAlmostEqual(Decimal(ranges[point]['implied_price']), Decimal(expected), places=20)
        ebitda = model['methods']['ev_ebitda']
        self.assertEqual(Decimal(ebitda['subject_denominator']), Decimal(28))
        self.assertAlmostEqual(Decimal(ebitda['peer_multiples']['BBB']), Decimal(820) / 36, places=20)
        self.assertIn('EV / EBITDA', worksheet.render(result))

    def test_missing_da_preserves_revenue_multiple(self):
        put(self.team / 'peer_0000000003_companyfacts_raw.json', xbrl(None))
        methods = self.calculate()['methods']
        self.assertIn('range', methods['ev_revenue'])
        self.assertIn('BBB', methods['ev_ebitda']['blocker'])
        self.assertIn('Depreciation', methods['ev_ebitda']['blocker'])

    def test_missing_or_multiple_share_class_counts_block_only_ev_methods(self):
        self.selection['candidates']['AAA']['profile']['listed_symbols'] = ['AAA', 'AAA-B']
        result = self.calculate()
        self.assertIn('share-class', result['peer_blockers']['AAA'])
        methods = result['methods']
        self.assertTrue(all('blocker' in method for method in methods.values()))

    def test_rejects_mismatched_or_premature_prices(self):
        self.assertIn('different market sessions',
                      self.calculate(subject_close={'trading_date': '2026-03-03'})['blocker'])
        self.closes = deepcopy(self.closes)
        self.closes['AAA']['trading_date'] = self.closes['BBB']['trading_date'] = '2026-01-02'
        self.assertIn('must predate', self.calculate()['blocker'])
