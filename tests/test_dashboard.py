"""Dashboard metrics and provenance from synthetic filings and market sessions."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas_market_calendars as calendars

from equity_desk import extract_facts
from integrated_desk import dashboard, market_history
from integrated_desk.storage import put
from tests.test_enterprise_comps import xbrl


CLOSE = {'ticker': 'TEST', 'trading_date': '2026-06-02', 'close': '75', 'source': 'Synthetic close',
         'source_url': 'https://example.test/close', 'calendar': 'NYSE'}
PROFILE = {'sic': '7372', 'listed_symbols': ['TEST']}


def history(*, omit_session=False, omit_range=False):
    def reader(symbol, start, end):
        metadata = {'symbol': symbol, 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York',
                    'instrumentType': 'EQUITY', 'fullExchangeName': 'Synthetic Exchange'}
        sessions = [day.date() for day in calendars.get_calendar('NYSE').valid_days(start, end)]
        if omit_session:
            sessions.pop(5)
        bars = [(day, str(72 + index % 8), '70', '80') for index, day in enumerate(sessions)]
        bars[0] = (sessions[0], '75', '60', '85')
        bars[-1] = (date.fromisoformat(CLOSE['trading_date']), '75', '71', '95')
        if omit_range:
            bars[0] = bars[0][:2]
        return metadata, bars

    return market_history.collect('TEST', CLOSE, reader=reader)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.team = Path(temp)
        self.raw = xbrl()
        self.facts = extract_facts(self.raw, '0000000001')

    def build(self, *, profile=PROFILE, prices=None, close=CLOSE, forward_eps=None):
        put(self.team / 'companyfacts_raw.json', self.raw)
        return dashboard.build(self.team, 'TEST', self.facts, close, prices or history(), profile, forward_eps)

    def test_subject_metrics_use_filed_operands_without_peers(self):
        prices = history()
        records = self.build(prices=prices)
        self.assertEqual(records['market_cap']['value'], '750')
        self.assertEqual(records['enterprise_value']['value'], '770')
        self.assertEqual(records['enterprise_value']['inputs']['period_end'], '2025-12-31')
        self.assertEqual(records['market_cap']['sources'][1]['tag'], 'us-gaap:CommonStockSharesOutstanding')
        self.assertTrue(records['ev_ebitda']['sources'][-1]['accn'])
        self.assertTrue(all(record['as_of'] == CLOSE['trading_date'] for key, record in records.items()
                            if key != 'exchange' and 'value' in record))
        self.assertIn('blocker', records['forward_pe'])
        self.assertEqual(records['exchange']['as_of'], prices['retrieved_on'])
        self.assertEqual(records['exchange']['claim_type'], 'Reported Fact')
        self.assertEqual(records['price_range']['value'], {'low': '60', 'high': '95'})
        self.assertEqual(records['price_range']['inputs']['high_date'], CLOSE['trading_date'])

    def test_same_session_share_count_and_dated_consensus(self):
        annual = self.facts['concepts']['revenue']['current']
        self.facts['concepts']['equity'] = {'current': {
            'val': 250, 'end': annual['end'], 'accn': annual['accn'], 'filed': annual['filed'],
            'unit': 'USD', 'tag': 'us-gaap:StockholdersEquity',
        }}
        forward = {'value': '5', 'period_end': '2026-12-31', 'observed_on': '2026-05-20',
                   'analysts': 12, 'source': 'Synthetic consensus', 'source_url': 'https://example.test/estimates'}
        records = self.build(close={**CLOSE, 'shares_outstanding': '20'}, forward_eps=forward)
        self.assertEqual(records['market_cap']['value'], '1500')
        self.assertEqual(records['forward_pe']['value'], '15')
        self.assertEqual(records['forward_pe']['inputs']['estimate_date'], '2026-05-20')
        self.assertEqual(records['price_book']['value'], '6')
        self.assertEqual(records['net_debt_equity']['value'], '0.08')

    def test_missing_inputs_preserve_independent_metrics(self):
        del self.raw['facts']['us-gaap']['CashAndCashEquivalentsAtCarryingValue']
        records = self.build(prices=history(omit_session=True))
        self.assertIn('every regular session', records['price_range']['blocker'])
        self.assertIn('blocker', records['enterprise_value'])
        self.assertIn('value', records['market_cap'])
        self.assertIn('value', records['pe'])
        self.assertIn('value', records['exchange'])

    def test_multi_class_issuer_and_missing_intraday_data_are_withheld(self):
        records = self.build(profile={**PROFILE, 'listed_symbols': ['TEST', 'TEST-B']},
                             prices=history(omit_range=True))
        self.assertIn('single SEC-listed symbol', records['market_cap']['blocker'])
        self.assertIn('intraday high and low', records['price_range']['blocker'])
