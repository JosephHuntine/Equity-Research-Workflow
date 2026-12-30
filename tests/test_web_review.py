"""Local browser endpoints tested with a synthetic signed research run."""
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from integrated_desk.operating_model import compute as compute_model
from integrated_desk.dashboard import market_metrics
from integrated_desk.publication import REVIEW_FILE
from integrated_desk.storage import digest, put
from integrated_desk.valuation_summary import compute as summarize
from tests.test_decision_valuation import annual_facts
from tests.test_dashboard import CLOSE, history
from tests.test_operating_model import inputs
from web_server import Jobs, handler


POLICY = {'dcf': {'weight_pct': 100, 'rationale': 'Cash flows reflect investment needs.'}}


def synthetic_run(output, *, blocked=False):
    root = output / 'synthetic_initiation'
    root.mkdir()
    facts = annual_facts()
    facts['concepts']['revenue']['current']['val'] = 1000
    close = {'trading_date': '2026-06-02', 'close': '75', 'source': 'Synthetic close'}
    model = compute_model(facts, inputs(), close)
    profile = {'sector': 'Technology', 'industry': 'Synthetic software', 'business_lines': ['enterprise applications']}
    selection = {
        'subject': profile, 'retrieved_at': '2026-06-02T21:15:00Z', 'selected': ['PEER'],
        'candidates': {'PEER': {'profile': profile, 'shared_business_lines': ['enterprise applications'], 'score': 76}},
    }
    peer_eps = {'val': 5, 'end': '2025-12-31', 'accn': 'test-peer-accession',
                'filing_url': 'https://example.test/peer-filing'}
    peer_valuation = {'reason': 'Two matched peers are required.',
                      'peer_observations': {'PEER': {'close': close, 'multiple': '15', 'eps': peer_eps}}}
    enterprise = {'peer_blockers': {'PEER': 'The reported cash balance was unavailable.'}}
    queue = {'worksheet_reconciliation': {'status': 'passed'}, 'items': [{
        'id': 'test_finding', 'severity': 'blocker' if blocked else 'review',
        'message': 'Review the cost of capital.', 'artifacts': ['worksheet/worksheet.json'], 'details': {},
    }]}
    packet = {
        'schema_version': 1,
        'company_profile': {'name': 'Synthetic Research Company', 'ticker': 'TEST', 'as_of': '2026-06-02T17:00:00-04:00'},
        'market_data': {'dated_close': close},
        'historical_financials': facts,
        'assumptions': {'operating_model': model['assumptions']},
        'forecasts': {'operating_forecast': {'scenarios': {key: value['forecast'] for key, value in model['scenarios'].items()}}},
        'valuation': {'summary': summarize({'operating_model': model}, POLICY, close),
                      'methods': {'market_comparables': peer_valuation}, 'enterprise_comparables': enterprise,
                      'wacc_terminal_growth_sensitivity': model['wacc_terminal_growth_sensitivity']},
        'analyst_guardrails': {
            'decision_status': 'withheld' if blocked else 'eligible_for_human_review',
            'publication_review': {'semantic_review_completed': True, 'automated_status': 'passed',
                                   'review_queue': queue, 'peer_selection': selection},
        },
        'evidence': [{'claim_id': 'N1', 'text': 'Annual revenue', 'status': 'VERIFIED', 'claim_type': 'Reported Fact',
                      'evidence': [{'source_id': 'fact:subject:revenue:current', 'quote': 'Reported revenue 1000'}]}],
    }
    put(root / 'research_packet.json', packet)
    report = root / 'final_report.md'
    report.write_text('# Synthetic research draft\n', encoding='utf-8')
    put(root / 'manifest.json', {'ticker': 'TEST', 'status': 'completed', 'final_sha256': digest(report),
                                 'artifacts': {'research_packet.json': digest(root / 'research_packet.json')}})
    return root


class WebReviewTests(unittest.TestCase):
    def setUp(self):
        self.workspace = self.enterContext(TemporaryDirectory())
        self.output = Path(self.workspace)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler(Jobs(self.output)))
        self.address = f'http://127.0.0.1:{self.server.server_port}'
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def request(self, path, data=None, *, origin=None):
        body = json.dumps(data).encode() if data is not None else None
        headers = {'Content-Type': 'application/json', 'Origin': origin or self.address} if body else {}
        return urlopen(Request(self.address + path, data=body, headers=headers), timeout=5)

    def json(self, path, data=None):
        with self.request(path, data) as response:
            return json.load(response)

    def test_structured_forecast_reprices_saved_report_without_gemini(self):
        synthetic_run(self.output)
        identifier = self.json('/api/latest')['id']
        payload = {'ticker': 'TEST', 'report_id': identifier,
                   'forecast_edits': {'scenarios': {'base': {'operating_margin': '0.17'}}}}
        with patch('integrated_desk.assumption_chat.interpret', side_effect=AssertionError('Gemini was called')):
            result = self.json('/api/assumptions', payload)
        preview = result['valuation_preview']
        self.assertEqual(preview['scenario_rates']['base']['operating_margin'], '0.17')
        self.assertTrue(preview['forecast']['base'])
        self.assertEqual(len(preview['sensitivity']), 9)
        self.assertEqual(result['valuation_weights'], POLICY)

    def test_draft_and_publication_round_trip_with_conflict_checks(self):
        root = synthetic_run(self.output)
        path = root / 'research_packet.json'
        packet = json.loads(path.read_bytes())
        packet['market_data']['dashboard_metrics'] = market_metrics('TEST', CLOSE, history())
        put(path, packet)
        manifest_path = root / 'manifest.json'
        manifest = json.loads(manifest_path.read_bytes())
        manifest['artifacts']['research_packet.json'] = digest(path)
        put(manifest_path, manifest)
        identifier = self.json('/api/latest')['id']
        endpoint = '/api/review/' + identifier
        view = self.json(endpoint)
        self.assertEqual(view['blockers'], [])
        self.assertEqual(view['packet']['evidence'][0]['status'], 'VERIFIED')
        self.assertEqual(view['tracking_options']['evidence'][0]['id'], 'N1')
        self.assertFalse((root / REVIEW_FILE).exists())
        decision = view['decision']
        thesis = {'id': 'operating-leverage', 'title': 'Operating leverage', 'statement': 'Recurring sales support margins.',
                  'financial_implication': 'Higher operating income improves cash conversion.',
                  'expected_outcome': {'metric': 'operating_margin_pct', 'operator': '>=', 'target': '18',
                                       'period_kind': 'annual', 'period_end': '2027-12-31'},
                  'status': 'Strengthening', 'evidence_ids': ['N1']}
        catalyst = {'id': 'annual-results', 'event': 'Publication of annual results',
                    'expected_date': '2028-02-15', 'expected_effect': 'Shows whether margins reach the threshold.',
                    'thesis_id': 'operating-leverage'}
        decision.update(company_overview='Subscription software.', investment_thesis=[thesis], catalysts=[catalyst],
                        rating='Hold', target_price_usd='90.00', horizon_months=12, approved_on='2026-06-02',
                        analyst_name='Test Analyst', analyst_email='analyst@example.test', produced_on='2026-06-02',
                        risks=['Renegotiation risk.'], assumptions_rationale='Reinvestment follows the saved forecast.',
                        valuation_rationale='The range supports this analyst scenario.')
        decision['dispositions']['test_finding'] = {'status': 'resolved', 'rationale': 'Reviewed the discount rate.'}
        payload = {'action': 'save', 'revision': view['revision'], 'decision': decision}
        with self.assertRaises(HTTPError) as refused:
            self.request(endpoint, payload, origin='http://example.test')
        self.assertEqual(refused.exception.code, 403)
        thesis['evidence_ids'] = ['unknown']
        with self.assertRaises(HTTPError) as bad_evidence:
            self.json(endpoint, payload)
        self.assertEqual(bad_evidence.exception.code, 400)
        thesis['evidence_ids'] = ['N1']
        catalyst['thesis_id'] = 'unknown'
        with self.assertRaises(HTTPError) as bad_link:
            self.json(endpoint, payload)
        self.assertEqual(bad_link.exception.code, 400)
        catalyst['thesis_id'] = thesis['id']
        saved = self.json(endpoint, payload)
        self.assertEqual(self.json(endpoint)['decision']['valuation_rationale'], decision['valuation_rationale'])
        self.assertEqual(self.json(endpoint)['decision']['investment_thesis'], [thesis])
        self.assertFalse(json.loads((root / REVIEW_FILE).read_bytes())['approved'])
        with self.assertRaises(HTTPError) as conflict:
            self.json(endpoint, payload)
        self.assertEqual(conflict.exception.code, 409)

        payload.update(action='publish', revision=saved['revision'])
        with self.assertRaises(HTTPError) as unapproved:
            self.json(endpoint, payload)
        self.assertEqual(unapproved.exception.code, 400)
        decision['approved'] = True
        published = self.json(endpoint, payload)['publication']
        report_endpoint = f'/api/published/{identifier}/{published}'
        with self.request(report_endpoint) as response:
            self.assertIn("script-src 'none'", response.headers['Content-Security-Policy'])
            html = response.read().decode()
            self.assertIn('Recurring sales support margins.', html)
            self.assertIn('Operating margin &gt;= 18%', html)
            self.assertIn('Strengthening', html)
            self.assertIn('2028-02-15', html)
            self.assertIn('Linked thesis Operating leverage', html)
            self.assertIn('href="#thesis-evidence-1"', html)
            self.assertIn('Industry and competitive positioning', html)
            self.assertIn('enterprise applications', html)
            self.assertIn('Comparable-company appendix', html)
            self.assertIn('test-peer-accession', html)
            self.assertIn('The reported cash balance was unavailable.', html)
            self.assertIn('The saved packet has no stock price series.', html)
            self.assertIn('Synthetic Exchange', html)
            self.assertIn('$60.00 to $95.00', html)
            self.assertIn('href="#dashboard-sources"', html)
            self.assertIn('Low on 2025-06-03. High on 2026-06-02.', html)
        self.assertEqual(self.json(endpoint)['published'][0]['revision'], published)
        self.assertFalse(json.loads((root / REVIEW_FILE).read_bytes())['approved'])
        (root / 'publication' / published / 'published_report.html').write_text('changed', encoding='utf-8')
        with self.assertRaises(HTTPError) as corrupt:
            self.request(report_endpoint)
        self.assertEqual(corrupt.exception.code, 404)

    def test_blocked_snapshot_still_accepts_a_working_draft(self):
        root = synthetic_run(self.output, blocked=True)
        endpoint = '/api/review/' + self.json('/api/latest')['id']
        view = self.json(endpoint)
        self.assertTrue(any('test_finding' in reason for reason in view['blockers']))
        decision = view['decision']
        decision['dispositions']['test_finding']['rationale'] = 'Review the next filing.'
        decision['investment_thesis'] = [{
            'id': 'work-in-progress', 'title': 'Draft thesis <script>', 'statement': '', 'financial_implication': '',
            'expected_outcome': {'metric': '', 'operator': '', 'target': '', 'period_kind': '', 'period_end': ''},
            'status': 'Unchanged', 'evidence_ids': [],
        }]
        preview = self.json(endpoint, {'action': 'preview', 'decision': decision, 'revision': None})['preview_html']
        self.assertIn('Draft preview · Approval pending', preview)
        self.assertIn('Draft thesis &lt;script&gt;', preview)
        self.assertIn('Thesis test pending.', preview)
        self.assertIn('test_finding', preview)
        self.assertNotIn('Analyst approval SHA-256', preview)
        self.assertFalse((root / REVIEW_FILE).exists())
        saved = self.json(endpoint, {'action': 'save', 'decision': decision, 'revision': None})
        self.assertEqual(saved['revision'], self.json(endpoint)['revision'])
        self.assertEqual(self.json(endpoint)['decision']['investment_thesis'][0]['title'], 'Draft thesis <script>')
        self.assertFalse((root / 'publication').exists())

    def test_launch_passes_a_validated_valuation_policy_to_the_existing_cli(self):
        called = threading.Event()
        observed = {}

        def process(argv, **kwargs):
            observed['policy'] = json.loads(Path(argv[argv.index('--valuation-policy') + 1]).read_bytes())
            observed['forecast_stdin'] = argv[argv.index('--forecast-assumptions') + 1]
            observed['mode'] = argv[argv.index('--mode') + 1]
            called.set()
            return SimpleNamespace(stdout=io.StringIO(), stdin=io.StringIO(), wait=lambda: 0)

        with patch('web_server.subprocess.Popen', side_effect=process):
            Jobs(self.output).launch('TEST', forecast_assumptions=inputs(), valuation_policy=POLICY)
            self.assertTrue(called.wait(5))
        self.assertEqual(observed, {'policy': POLICY, 'forecast_stdin': '-', 'mode': 'annual'})

    def test_assumption_chat_review_reaches_the_subprocess(self):
        from integrated_desk.assumption_chat import apply_message

        called = threading.Event()
        observed = {}

        def interpret(message, plan, env_file):
            result = {'reply': 'Applied to the base case.', 'changes': [
                {'scope': 'base', 'field': 'wacc', 'action': 'set', 'literal': '9%', 'quote': message}
            ]}
            return apply_message(plan, message, result)

        def process(argv, **kwargs):
            instructions = Path(argv[argv.index('--reviewed-instructions') + 1])
            observed.update(json.loads(instructions.read_bytes()))
            called.set()
            return SimpleNamespace(stdout=io.StringIO(), stdin=None, wait=lambda: 0)

        with (patch('web_server.assumption_chat.interpret', side_effect=interpret),
              patch('web_server.subprocess.Popen', side_effect=process)):
            synthetic_run(self.output)
            report_id = self.json('/api/latest')['id']
            other = self.json('/api/assumptions', {
                'ticker': 'OTHER', 'message': 'Use 9% WACC.', 'report_id': report_id,
            })
            self.assertIn('OTHER', other['valuation_preview']['blocker'])
            draft = self.json('/api/assumptions', {
                'ticker': ' test ', 'message': 'Use 9% WACC.', 'report_id': report_id,
            })
            self.assertEqual(draft['ticker'], 'TEST')
            self.assertEqual(draft['valuation_preview']['ticker'], 'TEST')
            self.assertEqual(draft['forecast_overrides'], {'scenarios': {'base': {'wacc': '0.09'}}})
            with self.assertRaises(HTTPError) as continue_error:
                self.json('/api/assumptions', {'ticker': 'OTHER', 'message': 'Use 9% WACC.', 'previous': draft['id']})
            self.assertEqual(continue_error.exception.code, 400)
            with self.assertRaises(HTTPError) as run_error:
                self.json('/api/run', {'target': 'OTHER', 'assumption_draft': draft['id']})
            self.assertEqual(run_error.exception.code, 400)
            self.assertFalse(called.is_set())
            self.json('/api/run', {'target': 'TEST', 'assumption_draft': draft['id']})
            self.assertTrue(called.wait(5))
        self.assertEqual(observed['source_messages'], ['Use 9% WACC.'])
        self.assertEqual(observed['forecast_overrides'], draft['forecast_overrides'])
