"""Forecast assumptions preserve filing provenance and analyst review limits."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from equity_desk import extract_facts
from integrated_desk.forecast_review import (
    REQUIRED_EVIDENCE, REVIEW_FILE, anchors, inputs_from_review, propose, validate_proposal,
)
from integrated_desk.research_packet import load_object
from integrated_desk.storage import put
from tests.test_equity_desk import annual, fixture


def sources():
    raw = fixture()
    gaap = raw['facts']['us-gaap']
    for tag, value in {
        'CashAndCashEquivalentsAtCarryingValue': 10, 'LongTermDebt': 30,
        'AccountsReceivableNetCurrent': 22, 'InventoryNet': 4, 'AccountsPayableCurrent': 8,
    }.items():
        row = annual(value)
        del row['start']
        gaap[tag] = {'units': {'USD': [row]}}
    for tag, value, unit in (
        ('WeightedAverageNumberOfDilutedSharesOutstanding', 12, 'shares'),
        ('Depreciation', 6, 'USD'), ('IncomeTaxesPaidNet', 5, 'USD'),
        ('IncomeLossFromContinuingOperationsBeforeIncomeTaxes', 20, 'USD'),
    ):
        gaap[tag] = {'units': {unit: [annual(value)]}}
    return extract_facts(raw, '0000000001'), raw


def proposal_for(baseline):
    cases = {}
    for scenario, direction in [('bear', -1), ('base', 0), ('bull', 1)]:
        rates = {}
        for rate, anchor in REQUIRED_EVIDENCE.items():
            if rate == 'wacc':
                value = Decimal('.10') - Decimal(direction) * Decimal('.01')
            elif rate == 'terminal_growth':
                value = Decimal('.02')
            else:
                value = Decimal(baseline[anchor]['value']) + Decimal(direction) * Decimal('.01')
            rates[rate] = {'value': float(value), 'rationale': 'Anchored to the saved annual basis.',
                           'evidence_ids': [anchor]}
        cases[scenario] = rates
    return cases


class ReceivablesForecastTests(unittest.TestCase):
    def test_broader_sec_receivables_basis_keeps_tag_and_limitation(self):
        facts, raw = sources()
        gaap = raw['facts']['us-gaap']
        gaap['ReceivablesNetCurrent'] = gaap.pop('AccountsReceivableNetCurrent')
        basis = anchors(facts, raw)['opening_operating_nwc']
        self.assertEqual(basis['value'], '18')
        self.assertEqual(basis['sources'][0]['tag'], 'us-gaap:ReceivablesNetCurrent')
        self.assertIn('nontrade balances', basis['basis'])


class ForecastReviewTests(unittest.TestCase):
    def test_bridge_and_estimates_have_independent_sources(self):
        facts, raw = sources()
        baseline = anchors(facts, raw)
        proposal = proposal_for(baseline)
        config = validate_proposal(proposal, baseline, {})
        self.assertEqual(config['opening_operating_nwc'], '18')
        self.assertEqual(config['debt'], '30')
        self.assertEqual(config['diluted_shares'], '12')
        self.assertEqual(baseline['cash']['sources'][0]['accn'], '0000000001-26-000001')
        with TemporaryDirectory() as tmp:
            team = Path(tmp)
            put(team / 'facts.json', facts)
            put(team / 'companyfacts_raw.json', raw)
            propose(team, 'fixture-key', calls_factory=lambda key, path: SimpleNamespace(
                call=lambda role, packet, schema: proposal))
            self.assertEqual(load_object(team / REVIEW_FILE)['status'], 'accepted_for_scenario_modeling')
            self.assertEqual(inputs_from_review(team, facts, raw), config)
            adjusted = deepcopy(raw)
            adjusted['facts']['us-gaap']['CashAndCashEquivalentsAtCarryingValue']['units']['USD'][0]['val'] = 99
            with self.assertRaisesRegex(ValueError, 'no longer match'):
                inputs_from_review(team, facts, adjusted)

    def test_unknown_citations_and_outlier_rates_are_rejected(self):
        baseline = anchors(*sources())
        proposal = proposal_for(baseline)
        proposal['base']['revenue_growth']['evidence_ids'].append('unknown_metric')
        with self.assertRaisesRegex(ValueError, 'evidence anchor'):
            validate_proposal(proposal, baseline, {})
        proposal = proposal_for(baseline)
        proposal['base']['wacc']['value'] = .90
        with self.assertRaisesRegex(ValueError, 'policy range'):
            validate_proposal(proposal, baseline, {})

    def test_missing_bridge_never_reaches_the_model(self):
        facts, raw = sources()
        del raw['facts']['us-gaap']['InventoryNet']
        with TemporaryDirectory() as tmp:
            team = Path(tmp)
            put(team / 'facts.json', facts)
            put(team / 'companyfacts_raw.json', raw)
            propose(team, 'fixture-key', calls_factory=lambda *args: self.fail('Model call must be blocked'))
            review = load_object(team / REVIEW_FILE)
            self.assertEqual(review['status'], 'blocked')
            self.assertIn('InventoryNet', review['reason'])

    def test_borrowing_and_notes_tags_feed_statement_facts_and_the_equity_bridge(self):
        _, raw = sources()
        gaap = raw['facts']['us-gaap']
        for tag in ('LongTermDebt', 'LongTermDebtNoncurrent', 'LongTermDebtCurrent'):
            gaap.pop(tag, None)
        for tag, value in (('DebtCurrent', 7), ('LongTermNotesPayable', 30), ('ShortTermBorrowings', 4)):
            row = annual(value)
            del row['start']
            gaap[tag] = {'units': {'USD': [row]}}
        facts = extract_facts(raw, '0000000001')
        self.assertEqual(facts['concepts']['current_debt']['current']['val'], 7)
        self.assertEqual(facts['concepts']['long_term_debt']['current']['val'], 30)
        baseline = anchors(facts, raw)
        self.assertEqual(baseline['debt']['value'], '37')
        self.assertEqual([row['tag'] for row in baseline['debt']['sources']],
                         ['us-gaap:DebtCurrent', 'us-gaap:LongTermNotesPayable'])
