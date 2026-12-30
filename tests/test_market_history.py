"""Price histories use explicit daily close evidence and a sealed reference session."""
from datetime import date
import unittest

from integrated_desk.market_history import collect


class MarketHistoryTests(unittest.TestCase):
    def setUp(self):
        self.receipt = {'trading_date': '2026-06-02', 'close': '75.00'}
        self.metadata = {'symbol': 'TEST', 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York',
                         'instrumentType': 'EQUITY', 'fullExchangeName': 'Synthetic exchange'}

    def test_normalizes_and_reconciles_observed_closes_within_the_request(self):
        def reader(symbol, start, end):
            if symbol == '^GSPC':
                return {**self.metadata, 'symbol': symbol, 'instrumentType': 'INDEX'}, [(start, 6000), (end, 6500)]
            self.assertEqual((symbol, start, end), ('TEST', date(2025, 6, 3), date(2026, 6, 2)))
            return self.metadata, [(date(2026, 6, 3), '99'), (end, '74.999999'), (start, '50.00')]

        result = collect('TEST', self.receipt, reader=reader)
        self.assertEqual(result['prices'], [{'date': '2025-06-03', 'close': '50.00'},
                                            {'date': '2026-06-02', 'close': '74.999999'}])
        self.assertEqual(result['reference_reconciliation']['difference_usd'], '0.000001')
        self.assertEqual(result['benchmark']['prices'][-1], {'date': '2026-06-02', 'close': '6500'})

    def test_missing_index_endpoint_keeps_stock_history_without_benchmark_prices(self):
        def reader(symbol, start, end):
            if symbol == '^GSPC':
                return {**self.metadata, 'symbol': symbol, 'instrumentType': 'INDEX'}, [(start, 6000)]
            return self.metadata, [(start, 50), (end, 75)]

        result = collect('TEST', self.receipt, reader=reader)
        self.assertEqual(len(result['prices']), 2)
        self.assertIn('endpoint', result['benchmark']['blocker'])
        self.assertNotIn('prices', result['benchmark'])

    def test_disagreement_preserves_price_operands_and_withholds_the_chart(self):
        result = collect('TEST', self.receipt, reader=lambda ticker, start, end: (
            self.metadata, [(start, '50'), (end, '76.01')]
        ))
        self.assertIn('disagree', result['blocker'])
        self.assertEqual(result['reference_reconciliation']['series_close'], '76.01')
        self.assertNotIn('prices', result)

    def test_mismatched_currency_and_missing_final_close_withhold_the_chart(self):
        result = collect('TEST', self.receipt, reader=lambda ticker, start, end: (
            {**self.metadata, 'currency': 'CAD'}, [(start, '50'), (end, '75')]
        ))
        self.assertIn('expected U.S. equity', result['blocker'])
        result = collect('TEST', self.receipt, reader=lambda ticker, start, end: (
            self.metadata, [(start, '50'), (date(2026, 5, 29), '75')]
        ))
        self.assertIn('reference session', result['blocker'])
        self.assertNotIn('prices', result)
