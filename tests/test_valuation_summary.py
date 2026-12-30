"""Synthetic methodology policy and valuation aggregation tests."""
import unittest
from decimal import Decimal

from integrated_desk.valuation_summary import compute, parse_policy


class ValuationSummaryTests(unittest.TestCase):
    def setUp(self):
        self.worksheet = {
            'operating_model': {
                'valuation_date': '2025-12-31',
                'scenarios': {name: {'dcf': {'implied_price': price}}
                              for name, price in zip(('bear', 'base', 'bull'), ('60', '100', '130'), strict=True)},
                'reverse_dcf': {'implied_operating_margin': '.22'},
            },
            'enterprise_comparables': {
                'trading_date': '2026-04-01',
                'methods': {'ev_ebitda': {'range': {
                    'low': {'implied_price': '90'}, 'median': {'implied_price': '120'},
                    'high': {'implied_price': '150'},
                }}},
            },
            'decision_valuations': {'pro_forma': {'base': '80', 'downside': '60'}},
        }
        self.policy = {
            'dcf': {'weight_pct': 60, 'rationale': 'Cash flow model reflects capital intensity.'},
            'ev_ebitda': {'weight_pct': 40, 'rationale': 'Comparable margins support this multiple.'},
            'pro_forma': {'weight_pct': 0, 'rationale': 'Used as a cross-check.'},
        }

    def test_available_ranges_do_not_set_weights(self):
        summary = compute(self.worksheet, None, None)
        self.assertEqual(summary['status'], 'pending_policy')
        self.assertIsNone(summary['weighted_indication'])
        self.assertTrue(all(not row['selected'] for row in summary['methods'].values()))
        self.assertEqual(summary['methods']['pro_forma']['low'], '60')
        self.assertEqual(summary['methods']['pro_forma']['high'], '80')
        self.assertEqual(summary['reverse_dcf']['weight_pct'], 0)

    def test_weights_reconcile_central_values_only(self):
        summary = compute(self.worksheet, self.policy, {'close': '95', 'trading_date': '2026-04-01'})
        self.assertEqual(summary['status'], 'pending_analyst_review')
        self.assertEqual(Decimal(summary['weighted_indication']), Decimal(108))
        self.assertEqual(summary['methods']['dcf']['basis_date'], '2025-12-31')
        self.assertEqual(summary['methods']['ev_ebitda']['basis_date'], '2026-04-01')
        self.assertEqual(summary['reference_close'], {'value': '95', 'date': '2026-04-01'})
        self.assertFalse(summary['methods']['pro_forma']['selected'])
        self.assertEqual(summary['methods']['dcf']['rationale'], self.policy['dcf']['rationale'])

    def test_missing_selected_method_blocks_without_reweighting(self):
        self.worksheet['operating_model']['scenarios']['bull']['dcf'] = {'blocker': 'Missing cash flow.'}
        summary = compute(self.worksheet, self.policy, None)
        self.assertEqual(summary['status'], 'blocked')
        self.assertEqual(summary['methods']['ev_ebitda']['weight_pct'], 40)
        self.assertIn('Missing cash flow', summary['selected_method_blockers']['dcf'])
        self.assertIsNone(summary['weighted_indication'])

    def test_inverted_scenarios_and_nonpositive_central_values_are_flagged(self):
        self.worksheet['operating_model']['scenarios']['bull']['dcf']['implied_price'] = '95'
        median = self.worksheet['enterprise_comparables']['methods']['ev_ebitda']['range']
        median['low']['implied_price'] = '-20'
        median['median']['implied_price'] = '0'
        summary = compute(self.worksheet, self.policy, None)
        self.assertIn('out of order', summary['selected_method_blockers']['dcf'])
        self.assertIn('positive central', summary['selected_method_blockers']['ev_ebitda'])
        self.assertIsNone(summary['weighted_indication'])

    def test_invalid_policy_errors(self):
        for data, message in (
            ({'reverse_dcf': {'weight_pct': 100, 'rationale': 'Diagnostic'}}, 'supported'),
            ({'dcf': {'weight_pct': 80, 'rationale': 'Scenario coverage'}}, 'total 100'),
            ({'dcf': {'weight_pct': True, 'rationale': 'Scenario coverage'}}, 'whole percent'),
            ({'dcf': {'weight_pct': 100, 'rationale': ' '}}, 'rationale'),
        ):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, message):
                parse_policy(data)
