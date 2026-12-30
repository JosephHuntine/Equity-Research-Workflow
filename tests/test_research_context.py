"""Exercise document budgeting with synthetic filing lines."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from integrated_desk.agents.research_context import select_research_packet
from integrated_desk.agents.team_runtime import SingleCalls


def packet():
    def rows(document, lines):
        return [
            {'source_id': f'{document}:L{i}', 'kind': 'line', 'document': document,
             'line': i, 'quote': line}
            for i, line in enumerate(lines, start=1)
        ]
    return {
        'task': 'Analyze the supplied filings.',
        'context': {
            'business': rows('annual', ['Company overview.', 'Products serve customers.',
                                       'Supply chain risks affect operations.'] + ['Other details.'] * 20),
            'mda': rows('management', ['Results of operations.', 'Cash flows reflect demand.',
                                       'Future outlook and debt.'] + ['Other details.'] * 20),
            'release': rows('release', ['Revenue increased.', 'Gross margin was stable.']),
        },
        'expected_output': {},
    }


def limited_budget(value):
    return {'fits': len(value['context']['business']) + len(value['context']['mda']) <= 16}


class ResearchContextTests(unittest.TestCase):
    def test_excerpt_keeps_release_and_original_lines(self):
        original = packet()
        before = deepcopy(original)
        selected, manifest = select_research_packet(original, limited_budget)
        self.assertEqual(original, before)
        self.assertEqual(selected['context']['release'], before['context']['release'])
        self.assertTrue(limited_budget(selected)['fits'])
        for group in ('business', 'mda'):
            self.assertTrue(all(row in before['context'][group] for row in selected['context'][group]))
            self.assertLess(manifest['groups'][group]['selected_count'], len(before['context'][group]))

    def test_repair_keeps_previously_cited_source(self):
        original = packet()
        original['expected_output']['previous_draft_to_repair'] = {'source_id': 'annual:L22'}
        selected, manifest = select_research_packet(original, limited_budget)
        self.assertIn('annual:L22', manifest['repair_cited_ids'])
        self.assertIn(original['context']['business'][21], selected['context']['business'])
        self.assertEqual(selected['expected_output']['previous_draft_to_repair'],
                         original['expected_output']['previous_draft_to_repair'])

    def test_packet_is_blocked_when_protected_content_exceeds_limit(self):
        with self.assertRaisesRegex(ValueError, 'request remains blocked'):
            select_research_packet(packet(), lambda _: {'fits': False})

    def test_small_request_is_sent_unchanged(self):
        original = packet()
        received = []

        def complete(**body):
            received.append(json.loads(body['messages'][1]['content']))
            content = '{"ok":true}'
            return SimpleNamespace(
                id='synthetic-response',
                choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=content))],
                model_dump=lambda **kwargs: {'choices': [{'message': {'content': content}}]},
            )

        schema = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok']}
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)))
        with tempfile.TemporaryDirectory() as temp:
            adapter = SingleCalls('fixture-key', Path(temp), client=client)
            self.assertEqual(adapter.call('Research Analyst', original, schema), {'ok': True})
        self.assertEqual(received, [original])
