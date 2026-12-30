"""Grounded chat edits, filing anchors, and deterministic valuation previews."""
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from openai import BadRequestError, RateLimitError

from integrated_desk.assumption_chat import (
    INPUT_FILE, PROVIDER_SCHEMA, AssumptionChatUnavailable, apply_message, approved_inputs,
    empty_plan, interpret, merge_forecast, preview_valuation,
)
from integrated_desk.forecast_review import anchors, propose, validate_proposal
from integrated_desk.storage import put
from integrated_desk.worksheet import compute
from tests.test_forecast_review import proposal_for, sources


def edit(scope, field, literal, quote, action='set'):
    return {'scope': scope, 'field': field, 'action': action, 'literal': literal, 'quote': quote}


def message(previous, text, *edits):
    return apply_message(previous, text, {'reply': 'Review these settings.', 'changes': list(edits)})


class AssumptionChatTests(unittest.TestCase):
    def test_base_override_preserves_spread_unless_another_case_explicitly_changes(self):
        facts, raw = sources()
        baseline = anchors(facts, raw)
        config = validate_proposal(proposal_for(baseline), baseline, {})
        config['scenarios']['bear']['terminal_growth'] = '0.015'
        config['scenarios']['base']['terminal_growth'] = '0.020'
        config['scenarios']['bull']['terminal_growth'] = '0.025'
        overrides = {'scenarios': {'base': {'terminal_growth': '0.025'}}}
        merged = merge_forecast(config, overrides)
        self.assertEqual(tuple(merged['scenarios'][case]['terminal_growth'] for case in ('bear', 'base', 'bull')),
                         ('0.020', '0.025', '0.030'))
        self.assertEqual(merged['scenarios']['bull']['wacc'], config['scenarios']['bull']['wacc'])
        overrides['scenarios']['bull'] = {'terminal_growth': '0.032'}
        merged = merge_forecast(config, overrides)
        self.assertEqual(merged['scenarios']['bull']['terminal_growth'], '0.032')
        self.assertEqual(config['scenarios']['bull']['terminal_growth'], '0.025')

    def test_preview_replays_a_previously_edited_forecast_from_its_reviewed_baseline(self):
        facts, raw = sources()
        anchors_from_sec = anchors(facts, raw)
        proposal = proposal_for(anchors_from_sec)
        proposal['bear']['terminal_growth']['value'] = .015
        proposal['bull']['terminal_growth']['value'] = .025
        initial = validate_proposal(proposal, anchors_from_sec, {})
        previous = {'scenarios': {'base': {'terminal_growth': '0.025'}}}
        initial['scenarios']['base']['terminal_growth'] = '0.025'
        packet = {
            'company_profile': {'ticker': 'TEST', 'as_of': '2026-06-02T17:00:00-04:00'},
            'assumptions': {'operating_model': initial, 'operating_model_review': {
                'status': 'accepted_for_scenario_modeling', 'anchors': anchors_from_sec,
                'proposal': proposal, 'reviewed_claims': {},
            }},
            'historical_financials': facts, 'market_data': {}, 'valuation': {},
        }
        updated = {'forecast_overrides': previous, 'valuation_weights': {}}
        preview = preview_valuation(packet, updated, previous)
        self.assertEqual(preview['scenario_rates']['base']['terminal_growth'], '0.025')
        self.assertEqual(preview['scenario_rates']['bull']['terminal_growth'], '0.030')

    def test_provider_errors_distinguish_rejected_requests_from_rate_limits(self):
        request = httpx.Request('POST', 'https://example.com')
        for status, kind, expected in ((400, BadRequestError, 503), (429, RateLimitError, 429)):
            response = httpx.Response(status, request=request, headers={'Retry-After': '30'})
            error = kind('provider diagnostic', response=response, body={})
            with (self.subTest(status=status),
                  patch('integrated_desk.assumption_chat.load_api_config', return_value={'gemini_key': 'synthetic'}),
                  patch('integrated_desk.assumption_chat.client_for') as factory):
                create = factory.return_value.__enter__.return_value.chat.completions.create
                create.side_effect = error
                with self.assertRaisesRegex(AssumptionChatUnavailable, f'HTTP {status}') as saved:
                    interpret('Set WACC to 9%.', empty_plan(), Path('unused.env'))
                self.assertEqual(saved.exception.status, expected)
                if status == 429:
                    self.assertIn('30 seconds', str(saved.exception))
                supplied = create.call_args.kwargs['response_format']['json_schema']['schema']
                self.assertEqual(supplied, PROVIDER_SCHEMA)
                self.assertNotIn('maxItems', supplied['properties']['changes'])

    def test_followups_preserve_existing_settings_and_check_policy_total(self):
        text = 'Set base WACC to 9%. Apply a 60% weight to DCF.'
        plan, _, warning = message(empty_plan(), text,
                                   edit('base', 'wacc', '9%', 'Set base WACC to 9%.'),
                                   edit('valuation', 'dcf', '60%', 'Apply a 60% weight to DCF.'))
        self.assertIn('60%', warning)
        self.assertEqual(plan['forecast_overrides']['scenarios']['base']['wacc'], '0.09')
        text = 'Use 40% for EV/EBITDA and forecast 6 years.'
        plan, _, warning = message(plan, text,
                                   edit('valuation', 'ev_ebitda', '40%', 'Use 40% for EV/EBITDA'),
                                   edit('all', 'years', '6', 'forecast 6 years.'))
        self.assertIsNone(warning)
        confirmed = approved_inputs(plan)
        self.assertEqual(confirmed['forecast_overrides']['years'], 6)
        self.assertEqual(confirmed['valuation_weights']['dcf']['weight_pct'], 60)
        plan, _, warning = message(plan, 'Use DCF only.',
                                   edit('valuation', 'ev_ebitda', '', 'Use DCF only.', 'clear'),
                                   edit('valuation', 'dcf', 'only', 'Use DCF only.'))
        self.assertIsNone(warning)
        self.assertEqual(approved_inputs(plan)['valuation_weights']['dcf']['weight_pct'], 100)

    def test_invented_quotes_figures_and_balance_sheet_mutations_are_rejected(self):
        text = 'Use 10% WACC.'
        with self.assertRaisesRegex(ValueError, 'did not match the quoted'):
            message(empty_plan(), text, edit('base', 'wacc', '12%', text))
        with self.assertRaisesRegex(ValueError, 'did not match your message'):
            message(empty_plan(), text, edit('base', 'wacc', '12%', 'Use 12% WACC.'))
        facts, raw = sources()
        baseline = anchors(facts, raw)
        config = validate_proposal(proposal_for(baseline), baseline, {})
        with self.assertRaisesRegex(ValueError, 'scenario rates'):
            merge_forecast(config, {'debt': '500'})

    def test_chat_reprices_saved_forecast_and_keeps_filed_balances_in_new_worksheet(self):
        facts, raw = sources()
        baseline = anchors(facts, raw)
        proposal = proposal_for(baseline)
        config = validate_proposal(proposal, baseline, {})
        text = 'Set base WACC to 9% and use DCF only.'
        plan, _, warning = message(empty_plan(), text,
                                   edit('base', 'wacc', '9%', text),
                                   edit('valuation', 'dcf', 'only', text))
        self.assertIsNone(warning)
        inputs = approved_inputs(plan)
        packet = {'company_profile': {'ticker': 'TEST', 'as_of': '2026-06-02T17:00:00-04:00'},
                  'historical_financials': facts, 'assumptions': {'operating_model': config},
                  'market_data': {'dated_close': None}, 'valuation': {}}
        preview = preview_valuation(packet, inputs)
        self.assertIn('base', preview['dcf'])
        self.assertEqual(preview['dcf']['base']['cash'], '10')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            team = root / 'team'
            put(team / 'facts.json', facts)
            put(team / 'companyfacts_raw.json', raw)
            put(root / 'inputs' / INPUT_FILE, inputs)
            propose(team, 'fixture-key', calls_factory=lambda key, path: SimpleNamespace(call=lambda *args: proposal))
            result = compute(team, {'low_rate': '.08', 'mid_rate': '.10'})
        model = result['operating_model']
        self.assertEqual(model['assumptions']['scenarios']['base']['wacc'], '0.09')
        self.assertEqual(Decimal(model['assumptions']['scenarios']['bear']['wacc']), Decimal('.10'))
        self.assertEqual((model['assumptions']['cash'], model['assumptions']['debt']), ('10', '30'))
        self.assertEqual(model['scenarios']['base']['dcf'], preview['dcf']['base'])
