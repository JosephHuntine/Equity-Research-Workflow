"""Offline regression coverage for automatic peers and publication review."""
import json
from pathlib import Path
import tempfile
import unittest

from integrated_desk.peer_selection import parse_override, select_peers
from integrated_desk.publication_review import review, render
from integrated_desk.storage import put
from tests.test_equity_desk import fixture


class IndustryFixture:
    def profile(self, ticker):
        cap = {'TEST': 1_000, 'NEAR': 980, 'MATCH': 940, 'SMALL': 45, 'OTHER': 1050}[ticker]
        profile = {
            'industryKey': 'fixture-industry', 'industry': 'Fixture industry', 'currency': 'USD',
            'country': 'United States', 'marketCap': cap, 'operatingMargins': .2,
            'longBusinessSummary': 'Supplies precision equipment to manufacturers and enterprise customers in the United States.',
        }
        if ticker == 'OTHER':
            profile.update(industryKey='other-industry')
        return profile

    def cohort(self, industry_key, ticker):
        return ['TEST', 'SMALL', 'MATCH', 'NEAR']


class SecFixture:
    def json(self, url):
        if '/companyfacts/' in url:
            return fixture()
        return {'sic': '0000' if url.endswith('5.json') else '1234'}


def close(symbol, cutoff):
    return {'ticker': symbol, 'close': '50', 'trading_date': '2026-03-02',
            'adjusted': False, 'price_field': 'Close', 'source_url': 'https://example.com/quote'}


class PeerSelectionTests(unittest.TestCase):
    def setUp(self):
        self.directory = {str(i): {'ticker': ticker, 'cik_str': i}
                          for i, ticker in enumerate(('TEST', 'NEAR', 'MATCH', 'SMALL', 'OTHER'), 1)}
        self.subject = {'ticker': 'TEST', 'cik': '0000000001'}

    def test_rank_uses_industry_cohort_with_or_without_user_candidates(self):
        for candidates in ([], ['SMALL', 'OTHER']):
            with self.subTest(candidates=candidates), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                selected = select_peers(root, SecFixture(), self.directory, self.subject,
                                        candidates, '2026-03-03T00:00:00-05:00',
                                        market=IndustryFixture(), close_reader=close)
                self.assertEqual(selected, ['NEAR', 'MATCH'])
                audit = json.loads((root / 'inputs/peer_selection.json').read_bytes())
                self.assertIsNone(audit['blocker'])
                self.assertEqual(audit['candidates']['NEAR']['factors']['customers'], 1)
                self.assertIsNone(audit['candidates']['NEAR']['factors']['regulation'])
                if candidates:
                    self.assertEqual(audit['candidates']['OTHER']['status'], 'rejected')

    def test_never_combines_different_sessions_or_share_classes(self):
        self.directory['3']['cik_str'] = 2

        def different_session(symbol, cutoff):
            receipt = close(symbol, cutoff)
            if symbol == 'SMALL':
                receipt['trading_date'] = '2026-03-03'
            return receipt

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = select_peers(root, SecFixture(), self.directory, self.subject,
                                    [], '2026-03-03T00:00:00-05:00',
                                    market=IndustryFixture(), close_reader=different_session)
            self.assertEqual(selected, [])
            audit = json.loads((root / 'inputs/peer_selection.json').read_bytes())
            self.assertIn('share class', audit['candidates']['MATCH']['reason'])
            self.assertIn('Fewer than two', audit['blocker'])
            self.assertEqual(json.loads((root / 'inputs/peer_closes.json').read_bytes()), {})

    def test_override_records_fit_and_never_falls_back_to_automatic_peers(self):
        override = parse_override('TEST', 'OTHER,NEAR', 'Compare the overlapping customer segment.')
        for same_session in (True, False):
            def read_close(symbol, cutoff):
                receipt = close(symbol, cutoff)
                if not same_session and symbol == 'OTHER':
                    receipt['trading_date'] = '2026-03-03'
                return receipt

            with self.subTest(same_session=same_session), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                result = select_peers(root, SecFixture(), self.directory, self.subject, [],
                                      '2026-03-05T00:00:00-05:00', market=IndustryFixture(),
                                      close_reader=read_close, override=override)
                saved = json.loads((root / 'inputs/peer_selection.json').read_bytes())
                self.assertEqual(saved['analyst_override'], override)
                self.assertEqual(set(saved['candidates']), {'OTHER', 'NEAR'})
                self.assertIsNone(saved['candidates']['OTHER']['score'])
                self.assertEqual(result, ['OTHER', 'NEAR'] if same_session else [])
                self.assertEqual(saved['blocker'] is None, same_session)

    def test_discovers_economic_peers_across_industries_and_rejects_label_only_matches(self):
        profiles = {
            'TEST': ('software-infrastructure', 1000, 'Cloud computing, enterprise resource planning, smartphones, and search advertising.'),
            'DEFENSE': ('software-infrastructure', 995, 'Data fusion for tactical military intelligence and investigations.'),
            'SECURITY': ('software-infrastructure', 980, 'Endpoint security products for network protection.'),
            'SEARCH': ('internet-content-information', 980, 'Search advertising and cloud infrastructure.'),
            'STORE': ('internet-retail', 600, 'Online stores, compute, storage, database, and logistics.'),
            'APPS': ('software-application', 400, 'Customer relationship management and sales workflow software.'),
            'DEVICE': ('consumer-electronics', 950, 'Smartphones, personal computers, and consumer electronics.'),
        }
        cohorts = {
            'software-infrastructure': ['DEFENSE', 'SECURITY'],
            'internet-content-information': ['SEARCH'], 'internet-retail': ['STORE'],
            'software-application': ['APPS'], 'consumer-electronics': ['DEVICE'],
        }

        class MultiLineMarket:
            def profile(self, ticker):
                industry, cap, summary = profiles[ticker]
                return {'industryKey': industry, 'marketCap': cap, 'longBusinessSummary': summary,
                        'country': 'United States', 'currency': 'USD', 'operatingMargins': .2}

            def cohort(self, industry, ticker):
                return cohorts.get(industry, [])

        class MultiIndustrySec(SecFixture):
            def json(self, url):
                if '/submissions/' in url:
                    return {'sic': url.rsplit('/', 1)[-1].removesuffix('.json')}
                return super().json(url)

        directory = {str(i): {'ticker': ticker, 'cik_str': i} for i, ticker in enumerate(profiles, 1)}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = select_peers(root, MultiIndustrySec(), directory, self.subject, (),
                                    '2026-03-03T00:00:00-05:00', market=MultiLineMarket(), close_reader=close)
            self.assertEqual(selected, ['SEARCH', 'DEVICE'])
            audit = json.loads((root / 'inputs/peer_selection.json').read_bytes())
            candidates = audit['candidates']
            self.assertEqual(candidates['SEARCH']['shared_business_lines'], ['cloud infrastructure', 'digital advertising'])
            self.assertEqual(candidates['DEVICE']['shared_business_lines'], ['consumer devices'])
            self.assertEqual(candidates['APPS']['qualification'], 'Shared business lines')
            self.assertEqual(candidates['STORE']['qualification'], 'Shared business lines')
            self.assertEqual(candidates['DEFENSE']['status'], 'rejected')
            self.assertEqual(candidates['SECURITY']['status'], 'rejected')
            self.assertEqual(audit['discovery_cohorts']['internet-retail'], ['STORE'])

    def test_draft_explains_corrected_claims_and_missing_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            put(root / 'team/run_status.json', {'status': 'needs_review', 'errors': []})
            put(root / 'team/review_final.json', {'Financial Analysis': ['Period mismatch']})
            put(root / 'team/verifier_output.json', {'semantic_completed': True, 'marks': [
                {'id': 'N1', 'mark': 'wrong', 'reason': 'Different reporting period', 'correction': '2'},
                {'id': 'N2', 'mark': 'unsupported', 'reason': 'Missing source', 'correction': None},
            ]})
            result = review(root)
            text = '\n'.join(render(result))
            self.assertIn('Draft', text)
            self.assertIn('sign-off is pending', text)
            self.assertIn('Period mismatch', text)
            self.assertIn('Correction recorded', text)
            self.assertIn('Missing source', text)
            self.assertIn('dated reference close', text)
