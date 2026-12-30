"""Exercise the linked statements and publication view with synthetic SEC facts."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from integrated_desk import operating_model, published_report, review_queue, worksheet
from integrated_desk.storage import put
from tests.test_decision_valuation import annual_facts
from tests.test_equity_desk import annual
from tests.test_operating_model import inputs


def sources():
    facts = annual_facts()
    facts['concepts']['revenue']['current']['val'] = 1000
    facts['cik'] = '0000000001'
    gaap = {}
    for tag, value in {
        'Assets': 600, 'Liabilities': 150, 'StockholdersEquity': 450,
        'CashAndCashEquivalentsAtCarryingValue': 10, 'PropertyPlantAndEquipmentNet': 300,
        'AccountsReceivableNetCurrent': 70, 'InventoryNet': 50, 'AccountsPayableCurrent': 20,
        'DebtLongtermAndShorttermCombinedAmount': 50,
    }.items():
        row = annual(value)
        del row['start']
        gaap[tag] = {'units': {'USD': [row]}}
    return facts, {'facts': {'us-gaap': gaap}}


def financed_inputs():
    config = inputs()
    config['financing'] = [
        {'interest_rate': '.10', 'borrowings': '24', 'repayments': '14', 'dividends': '10'},
        {'interest_rate': '.10', 'borrowings': '0', 'repayments': '8', 'dividends': '2'},
    ]
    return config


class LinkedStatementsTests(unittest.TestCase):
    def setUp(self):
        self.facts, self.raw = sources()
        self.config = financed_inputs()

    def compute(self):
        return operating_model.compute(self.facts, self.config, None, raw=self.raw)

    def test_linked_schedules_reconcile_and_do_not_change_unlevered_valuation(self):
        model = self.compute()
        linked = model['linked_statements']
        before, after = linked['scenarios']['base']['rows']
        self.assertEqual(linked['opening_balance']['sources']['assets'][0]['accn'], '0000000001-26-000001')
        self.assertEqual(Decimal(before['income_statement']['net_income']), Decimal('161.25'))
        self.assertEqual(Decimal(before['cash_flow']['operating_cash_flow']), Decimal('195.25'))
        self.assertEqual(Decimal(before['balance_sheet']['assets']), Decimal('763.25'))
        self.assertEqual(Decimal(before['balance_sheet']['cash']), Decimal('150.25'))
        self.assertEqual(Decimal(after['debt_schedule']['interest']), Decimal(6))
        self.assertEqual(Decimal(after['balance_sheet']['debt']), Decimal(52))
        self.assertEqual(list(review_queue.failures(model)), [])
        legacy = operating_model.compute(self.facts, inputs(), None)
        self.assertEqual(model['scenarios'], legacy['scenarios'])

    def test_bad_sources_and_invalid_financing_have_specific_blockers(self):
        self.config['cash'] = '12'
        self.assertIn('must match', self.compute()['linked_statements']['blocker'])
        self.config['cash'] = '10'
        self.raw['facts']['us-gaap']['Assets']['units']['USD'][0]['val'] = 601
        self.assertIn('do not equal', self.compute()['linked_statements']['blocker'])
        self.config['financing'].pop()
        with self.assertRaisesRegex(ValueError, 'one financing entry'):
            self.compute()

    def test_cash_shortfall_is_visible_and_does_not_create_new_debt(self):
        self.config['financing'][1]['dividends'] = '1000'
        model = self.compute()
        linked = model['linked_statements']
        base = linked['scenarios']['base']
        self.assertEqual(base['blocked_year'], 2)
        self.assertEqual(len(base['rows']), 1)
        self.assertGreater(Decimal(base['funding_gap']), 0)
        with TemporaryDirectory() as path:
            queue = review_queue.build(Path(path), {'operating_model': model})
        item = next(item for item in queue['items'] if item['id'] == 'base_financing_shortfall')
        self.assertEqual(item['details']['funding_gap_usd'], base['funding_gap'])
        self.assertIn('Funding gap', published_report.linked_statement_appendix(linked, {}))

    def test_worksheet_and_report_consume_the_saved_plan_and_detect_mismatches(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            team = root / 'team'
            put(team / 'facts.json', self.facts)
            put(team / 'companyfacts_raw.json', self.raw)
            put(root / 'inputs/forecast_assumptions.json', self.config)
            result = worksheet.compute(team, {})
            self.assertIn('Linked statement and debt schedule', worksheet.render(result))
            linked = result['operating_model']['linked_statements']
            self.assertIn('Ending debt', published_report.linked_statement_appendix(linked, {}))
            changed = deepcopy(result)
            model = changed['operating_model']
            model['scenarios']['bear']['dcf']['net_debt'] = '0'
            model['linked_statements']['scenarios']['base']['rows'][0]['cash_flow']['ending_cash'] = '1'
            queue = review_queue.build(root, changed)
            evidence = next(item for item in queue['items'] if item['id'] == 'model_bridge_reconciliation')
            self.assertEqual(evidence['severity'], 'blocker')
            self.assertEqual({check['check'] for check in evidence['details']['checks']},
                             {'dcf_equity_bridge', 'cash_rollforward'})
