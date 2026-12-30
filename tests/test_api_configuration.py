"""Credential routing tests use synthetic keys and never call Gemini."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from integrated_desk.agents.model_api import GEMINI_SETTINGS, load_api_config, verify_gemini_access


class ApiConfigurationTests(unittest.TestCase):
    def test_gemini_alias_and_optional_providers_are_loaded(self):
        with TemporaryDirectory() as temp, patch.dict('os.environ', {}, clear=True):
            path = Path(temp) / '.env'
            path.write_text('GEMINI_API_KEY=synthetic-gemini\nLSEG_APP_KEY=synthetic-lseg\n'
                            'FINANCIAL_DATASETS_API_KEY=synthetic-market\nOPENAI_API_KEY=synthetic-other\n',
                            encoding='utf-8')
            config = load_api_config(path)
            self.assertEqual(config['gemini_key'], 'synthetic-gemini')
            self.assertEqual(config['LSEG_APP_KEY'], 'synthetic-lseg')
            self.assertEqual(config['FINANCIAL_DATASETS_API_KEY'], 'synthetic-market')
            self.assertNotIn('OPENAI_API_KEY', config)

    def test_standalone_key_is_diagnosed_without_echoing_it(self):
        with TemporaryDirectory() as temp, patch.dict('os.environ', {}, clear=True):
            path = Path(temp) / '.env'
            path.write_text('AQ.synthetic-secret\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'standalone line') as raised:
                load_api_config(path)
            self.assertNotIn('synthetic-secret', str(raised.exception))

    def test_openai_key_is_never_sent_to_gemini(self):
        with TemporaryDirectory() as temp, patch.dict('os.environ', {'GOOGLE_API_KEY': 'sk-synthetic'}, clear=True):
            path = Path(temp) / '.env'
            with self.assertRaisesRegex(ValueError, 'contains an OpenAI key'):
                load_api_config(path)
            path.write_text('GEMINI_API_KEY=synthetic-gemini\n', encoding='utf-8')
            self.assertEqual(load_api_config(path)['gemini_key'], 'synthetic-gemini')

    def test_connection_check_retrieves_research_model(self):
        client = MagicMock()
        with patch('integrated_desk.agents.model_api.client_for', return_value=client) as factory:
            verify_gemini_access('synthetic-gemini')
        factory.assert_called_once_with('synthetic-gemini')
        client.__enter__.return_value.models.retrieve.assert_called_once_with(
            GEMINI_SETTINGS.model, timeout=15)
