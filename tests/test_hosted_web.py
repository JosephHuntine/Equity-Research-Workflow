from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.test_web_review import synthetic_run
from web_server import Jobs, handler


class HostedWebTests(unittest.TestCase):
    origin = 'https://desk.example.test'

    def setUp(self):
        self.output = Path(self.enterContext(TemporaryDirectory()))
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler(Jobs(self.output), public_origin=self.origin))
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def request(self, path, user, data=None, *, origin=None):
        headers = {'X-Desk-User': user} if user is not None else {}
        if origin is not None:
            headers['Origin'] = origin
        body = json.dumps(data).encode() if data is not None else None
        address = f'http://127.0.0.1:{self.server.server_port}'
        with urlopen(Request(address + path, data=body, headers=headers), timeout=5) as response:
            return json.load(response)

    def assert_status(self, status, *args, **kwargs):
        with self.assertRaises(HTTPError) as error:
            self.request(*args, **kwargs)
        self.assertEqual(error.exception.code, status)

    def test_accounts_have_separate_reports_and_assumption_drafts(self):
        alice = self.output / 'alice'
        alice.mkdir()
        synthetic_run(alice)
        self.assert_status(403, '/api/latest', None)
        self.assert_status(403, '/api/latest', '../alice')
        identifier = self.request('/api/latest', 'alice')['id']
        endpoint = f'/api/review/{identifier}'
        self.assert_status(404, '/api/latest', 'bob')
        self.assert_status(404, endpoint, 'bob')
        review = self.request(endpoint, 'alice')
        payload = {'action': 'save', 'revision': review['revision'], 'decision': review['decision']}
        self.assert_status(404, endpoint, 'bob', payload, origin=self.origin)
        self.assert_status(403, endpoint, 'alice', payload)
        self.assert_status(403, endpoint, 'alice', payload, origin='https://other.example.test')
        self.assertIn('revision', self.request(endpoint, 'alice', payload, origin=self.origin))

        draft = self.request('/api/assumptions', 'alice', {
            'ticker': 'TEST', 'report_id': identifier,
            'forecast_edits': {'scenarios': {'base': {'operating_margin': '0.17'}}},
        }, origin=self.origin)
        self.assert_status(400, '/api/run', 'bob', {
            'target': 'TEST', 'assumption_draft': draft['id'],
        }, origin=self.origin)

    def test_hosted_run_slot_is_per_account(self):
        finish = threading.Event()
        started = Queue()

        def mock_process(*args, **kwargs):
            started.put(None)
            return SimpleNamespace(stdin=None, stdout=[], wait=lambda: 0 if finish.wait(5) else 1)

        with patch('web_server.subprocess.Popen', side_effect=mock_process):
            try:
                payload = {'target': 'TEST'}
                self.assertIn('id', self.request('/api/run', 'alice', payload, origin=self.origin))
                started.get(timeout=5)
                self.assert_status(429, '/api/run', 'alice', payload, origin=self.origin)
                self.assertIn('id', self.request('/api/run', 'bob', payload, origin=self.origin))
                started.get(timeout=5)
            finally:
                finish.set()
