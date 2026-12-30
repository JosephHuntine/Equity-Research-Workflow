"""Group verified statement rows without changing reported amounts or sources."""
import unittest

from integrated_desk.statement_highlights import grouped_highlights


class GroupedStatementTests(unittest.TestCase):
    def test_statement_rows_share_issuer_period_and_filing_headings(self):
        report = (
            '### Financial statement highlights\n\n'
            '- TEST (subject) | revenue (current period): 1000 [source: subject us-gaap:Revenues; '
            'start=2025-01-01; end=2025-12-31; filing=test-filing; unit=USD]\n\n'
            '- TEST (subject) | diluted eps (current period): 2.4 [source: subject us-gaap:EarningsPerShareDiluted; '
            'start=2025-01-01; end=2025-12-31; filing=test-filing; unit=USD/shares]\n\n'
            '- TEST (subject) | revenue (prior period): 950 [source: subject us-gaap:Revenues; '
            'start=2024-01-01; end=2024-12-31; filing=test-filing; unit=USD]\n\n'
            '- TEST (subject) | equity (current period): 400 [source: subject us-gaap:StockholdersEquity; '
            'start=None; end=2025-12-31; filing=test-filing; unit=USD]\n\n'
            '- operating_margin_pct: 200 / 1000 * 100 = 20 [source: subject us-gaap:OperatingIncomeLoss; '
            'start=2025-01-01; end=2025-12-31; filing=test-filing; unit=USD]\n\n'
            '## Risks\nOriginal claim.\n'
        )
        text = grouped_highlights(report)
        self.assertEqual(text.count('SEC filing test-filing'), 3)
        self.assertEqual(text.count('2025-01-01 to 2025-12-31'), 1)
        self.assertIn('| Revenue | 1,000 | USD | us-gaap:Revenues |', text)
        self.assertIn('| Diluted EPS | 2.4 | USD/shares | us-gaap:EarningsPerShareDiluted |', text)
        self.assertIn('As of 2025-12-31', text)
        self.assertIn('TEST (subject) · Operating margin (%) · 200 / 1000 * 100 = 20', text)
        self.assertTrue(text.endswith('## Risks\nOriginal claim.\n'))
        self.assertEqual(grouped_highlights(text), text)

    def test_legacy_missing_rows_with_matching_neighbor_issuer_are_attributed_once(self):
        report = ('### Financial statement highlights\n\n'
                  '- PEER (peer) | equity (current period): 100 [source: 0000000002 us-gaap:StockholdersEquity; '
                  'start=None; end=2025-12-31; filing=other-filing; unit=USD]\n\n'
                  '- long_term_debt: unavailable.\n\n- long_term_debt: unavailable.\n\n'
                  '- PEER (peer) | operating cash flow (current period): 12 [source: 0000000002 us-gaap:NetCash; '
                  'start=2025-01-01; end=2025-12-31; filing=other-filing; unit=USD]\n')
        text = grouped_highlights(report)
        self.assertIn('PEER (peer) · Long term debt.', text)
        self.assertEqual(text.count('Long term debt'), 1)
