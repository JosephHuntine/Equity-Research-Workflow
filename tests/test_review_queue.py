"""Offline Analyst Guardrails checks using synthetic filings and market receipts."""
import tempfile
import unittest
from pathlib import Path

from integrated_desk.operating_model import compute as compute_model
from integrated_desk.review_queue import (
    WORKSHEET_VIEW, build, challenge_financials, challenge_valuation, check_freshness, check_source_conflicts,
)
from integrated_desk.worksheet import render
from tests.test_decision_valuation import annual_facts
from tests.test_operating_model import inputs


class ReviewQueueTests(unittest.TestCase):
    def setUp(self):
        self.run_input = {'started_at': '2026-12-17T11:00:00-05:00',
                          'price_cutoff': '2026-12-17T11:00:00-05:00'}

    def test_freshness_uses_frozen_run_date_and_respects_intraday_cutoff(self):
        facts = {'mode': 'annual', 'current_period': {'end': '2025-12-31'}}
        fresh_close = {'trading_date': '2026-12-16', 'regular_session_close': '2026-12-16T21:00:00Z'}
        self.assertEqual(list(check_freshness(self.run_input, facts, fresh_close)), [])
        fresh_close.update(trading_date='2026-12-17', regular_session_close='2026-12-17T21:00:00Z')
        (item,) = check_freshness(self.run_input, facts, fresh_close)
        self.assertEqual(item['id'], 'close_age')
        self.assertIn('not completed', item['message'])
        self.assertEqual(item['severity'], 'blocker')
        historical = {'date': '2026-12-08'}
        cutoff = {**self.run_input, 'price_cutoff': '2026-12-08T18:00:00-05:00'}
        (item,) = check_freshness(cutoff, facts, historical)
        self.assertEqual(item['details']['age_days'], 9)

    def test_quarterly_freshness_does_not_use_annual_limit(self):
        facts = {'mode': 'quarterly', 'current_period': {'end': '2026-06-30'}}
        (item,) = check_freshness(self.run_input, facts, {})
        self.assertEqual(item['id'], 'filing_period_age')
        self.assertEqual(item['details']['max_age_days'], 150)

    def test_sec_comparison_ignores_separate_accessions_and_contexts(self):
        selected = {'tag': 'us-gaap:Revenue', 'unit': 'USD', 'accn': 'test-001',
                    'start': '2025-01-01', 'end': '2025-12-31', 'val': 100}
        candidates = [selected, {**selected, 'accn': 'test-002', 'val': 105},
                      {**selected, 'start': '2025-10-01', 'val': 25}]
        raw = {'facts': {'us-gaap': {'Revenue': {'units': {'USD': candidates}}}}}
        facts = {'concepts': {'revenue': {'current': selected}}}
        self.assertEqual(list(check_source_conflicts(facts, raw, {})), [])
        candidates.append({**selected, 'val': 101})
        (item,) = check_source_conflicts(facts, raw, {})
        self.assertEqual(item['severity'], 'blocker')
        self.assertEqual(item['details']['accession'], 'test-001')
        self.assertEqual(item['details']['values'], ['100', '101'])

    def test_market_disagreement_is_review_only_and_requires_same_date(self):
        secondary = {'date': '2026-12-17', 'close': '100.10', 'source': 'Secondary test feed'}
        close = {'date': '2026-12-17', 'close': '100.00', 'source': 'Primary test feed',
                 'financial_datasets_cross_check': secondary}
        (item,) = check_source_conflicts({}, {}, close)
        self.assertEqual(item['severity'], 'review')
        self.assertIn('adjustment conventions', item['message'])
        secondary['date'] = '2026-12-16'
        self.assertEqual(list(check_source_conflicts({}, {}, close)), [])

    def test_red_team_uses_only_matching_base_wacc_sensitivity(self):
        facts = annual_facts()
        facts['concepts']['revenue']['current']['val'] = 1000
        assumptions = inputs()
        assumptions['scenarios']['base']['wacc'] = '0.05'
        model = compute_model(facts, assumptions, None)
        (item,) = challenge_valuation(model)
        self.assertEqual(item['category'], 'red_team')
        self.assertEqual(item['severity'], 'review')
        self.assertEqual(item['details']['stressed_terminal_growth'], '0.01')
        cell = next(row for row in model['wacc_terminal_growth_sensitivity']
                    if row['wacc'] == '0.05' and row['terminal_growth'] == '0.01')
        self.assertEqual(item['details']['stressed_price'], cell['implied_price'])

    def test_worksheet_reconciliation_distinguishes_passed_failed_and_missing(self):
        worksheet = {'mode': 'annual', 'inputs': {}, 'calculations': {}, 'unavailable': {}, 'limitations': ''}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            view = root / WORKSHEET_VIEW
            view.parent.mkdir()
            self.assertEqual(build(root, worksheet)['worksheet_reconciliation']['status'], 'unavailable')
            view.write_text(render(worksheet), encoding='utf-8')
            result = build(root, worksheet)
            self.assertEqual(result['worksheet_reconciliation']['status'], 'passed')
            self.assertEqual(result['items'], [])
            view.write_text(render(worksheet) + 'Injected value: 123', encoding='utf-8')
            result = build(root, worksheet)
            self.assertEqual(result['worksheet_reconciliation']['status'], 'failed')
            self.assertEqual(result['items'][0]['id'], 'worksheet_reconciliation')

    def test_red_team_uses_matched_cash_conversion_debt_and_reverse_dcf(self):
        facts = annual_facts()
        for key, current, prior in (('operating_cash_flow', 80, 95), ('long_term_debt', 40, 10),
                                    ('current_debt', 5, 5), ('equity', 100, 100)):
            facts['concepts'][key] = {}
            for period, amount in (('current', current), ('prior', prior)):
                row = {**facts['concepts']['revenue'][period], 'val': amount}
                if key != 'operating_cash_flow':
                    del row['start']
                facts['concepts'][key][period] = row
        reverse = {'margin_difference': '0.03', 'base_operating_margin': '0.15',
                   'implied_operating_margin': '0.18', 'close_date': '2026-04-01'}
        items = list(challenge_financials(facts, {'reverse_dcf': reverse}))
        self.assertEqual({row['id'] for row in items},
                         {'cash_conversion_deterioration', 'leverage_deterioration', 'market_margin_countercase'})
        self.assertTrue(all(row['severity'] == 'review' for row in items))
        facts['concepts']['current_debt']['prior']['accn'] = 'different-filing'
        self.assertNotIn('leverage_deterioration', {row['id'] for row in challenge_financials(facts, {})})
