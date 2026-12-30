"""Synthetic forecast and DCF checks with independently calculated expectations."""
import json
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from integrated_desk.operating_model import compute, parse_assumptions
from tests.test_decision_valuation import annual_facts


def inputs():
    template = Path(__file__).resolve().parents[1] / 'examples' / 'forecast_assumptions.json'
    assumptions = json.loads(template.read_bytes())
    assumptions.update(years=2, opening_operating_nwc='100', debt='50', cash='10', diluted_shares='10')
    return assumptions


class OperatingModelTests(unittest.TestCase):
    def setUp(self):
        self.facts = annual_facts()
        self.facts['concepts']['revenue']['current']['val'] = 1000
        self.config = inputs()

    def test_operating_cash_flow_terminal_value_and_equity_bridge_reconcile(self):
        model = compute(self.facts, self.config, None)
        scenario = model['scenarios']['base']
        year_one, year_two = scenario['forecast']
        self.assertEqual(Decimal(year_one['change_in_operating_nwc']), Decimal(10))
        self.assertEqual(Decimal(year_one['unlevered_free_cash_flow']), Decimal(144))
        self.assertEqual(Decimal(year_two['unlevered_free_cash_flow']), Decimal('158.4'))
        value = scenario['dcf']
        self.assertEqual(Decimal(value['terminal_year']['unlevered_free_cash_flow']), Decimal('170.368'))
        ev = Decimal(144) / Decimal('1.1') + (
            Decimal('158.4') + Decimal('170.368') / Decimal('.08')) / Decimal('1.21')
        self.assertAlmostEqual(Decimal(value['enterprise_value']), ev, places=20)
        self.assertAlmostEqual(Decimal(value['implied_price']), (ev - 40) / 10, places=20)
        self.assertEqual(model['annual_revenue']['source']['accn'], '0000000001-26-000001')
        self.assertNotEqual(model['scenarios']['bear']['forecast'], model['scenarios']['bull']['forecast'])

    def test_sensitivity_center_matches_base_and_reverse_recovers_base_margin(self):
        initial = compute(self.facts, self.config, None)
        price = initial['scenarios']['base']['dcf']['implied_price']
        close = {'trading_date': '2026-06-02', 'close': price}
        result = compute(self.facts, self.config, close)
        grid = result['wacc_terminal_growth_sensitivity']
        self.assertEqual(len(grid), 9)
        self.assertEqual(grid[4]['implied_price'], price)
        self.assertGreater(Decimal(grid[1]['implied_price']), Decimal(grid[7]['implied_price']))
        self.assertAlmostEqual(Decimal(result['reverse_dcf']['implied_operating_margin']),
                               Decimal('.20'), places=16)

    def test_missing_inputs_and_look_ahead_are_explicit(self):
        self.assertIn('assumptions file', compute(self.facts, None, None)['blocker'])
        self.assertIn('annual revenue', compute({'mode': 'quarterly'}, self.config, None)['blocker'])
        quote = {'trading_date': '2026-01-02', 'close': '100'}
        reverse = compute(self.facts, self.config, quote)['reverse_dcf']
        self.assertIn('filing date', reverse['blocker'])
        quote['trading_date'] = '2026-06-02'
        quote['close'] = '99999'
        self.assertIn('between 0% and 100%', compute(self.facts, self.config, quote)['reverse_dcf']['blocker'])

    def test_invalid_inputs_and_unsupported_terminal_cash_flow(self):
        invalid = deepcopy(self.config)
        invalid['scenarios']['base']['wacc'] = invalid['scenarios']['base']['terminal_growth']
        with self.assertRaisesRegex(ValueError, 'WACC above terminal growth'):
            parse_assumptions(invalid)
        invalid['scenarios']['base']['wacc'] = 'NaN'
        with self.assertRaisesRegex(ValueError, 'finite number'):
            parse_assumptions(invalid)
        self.config['scenarios']['base']['capex_to_sales'] = '0.40'
        scenario = compute(self.facts, self.config, None)['scenarios']['base']
        self.assertIn('nonpositive', scenario['dcf']['blocker'])
        self.assertEqual(len(scenario['forecast']), 2)
