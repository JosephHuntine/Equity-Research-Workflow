from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.test_web_review import synthetic_run
from web_server import Jobs, PublicDesk, handler, load_render_secret


class RenderConfigurationTests(unittest.TestCase):
    def test_uploaded_dotenv_supplies_missing_gemini_key(self):
        directory = self.enterContext(TemporaryDirectory())
        path = Path(directory) / '.env'
        path.write_text('GEMINI_API_KEY=synthetic-key\nSEC_USER_AGENT=Ignored contact\nWRDS_PASSWORD=ignored\n',
                        encoding='utf-8-sig')
        with patch.dict(os.environ, {'SEC_USER_AGENT': 'Test contact test@example.test'}, clear=True):
            load_render_secret(path)
            self.assertEqual(os.environ['GEMINI_API_KEY'], 'synthetic-key')
            self.assertEqual(os.environ['SEC_USER_AGENT'], 'Test contact test@example.test')
            self.assertNotIn('WRDS_PASSWORD', os.environ)


class PublicWebTests(unittest.TestCase):
    origin = 'https://desk.example.test'

    def setUp(self):
        self.desk = PublicDesk(None, daily_runs=2, daily_chats=0)
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(Jobs('.'), public_origin=self.origin, public_desk=self.desk))
        self.address = f'http://127.0.0.1:{server.server_port}'
        self.addCleanup(self.cleanup_sessions)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

    def cleanup_sessions(self):
        for session in self.desk.sessions.values():
            session.directory.cleanup()

    def request(self, path, *, cookie=None, data=None, origin=None):
        headers = {}
        if cookie:
            headers['Cookie'] = cookie
        if origin:
            headers['Origin'] = origin
        body = json.dumps(data).encode() if data is not None else None
        return urlopen(Request(self.address + path, data=body, headers=headers), timeout=5)

    def assert_status(self, status, path, **kwargs):
        with self.assertRaises(HTTPError) as error:
            self.request(path, **kwargs)
        self.assertEqual(error.exception.code, status)
        self.assertIsNone(error.exception.headers.get('Set-Cookie'))

    def launch(self):
        with self.request('/api/run', data={'target': 'TEST'}, origin=self.origin) as response:
            self.assertEqual(response.status, 202)
            cookie = response.headers['Set-Cookie']
            for attribute in ('Secure', 'HttpOnly', 'SameSite=Strict'):
                self.assertIn(attribute, cookie)
            return json.load(response)['id'], cookie.split(';', 1)[0]

    def test_anonymous_live_entry_point_isolates_reports_and_enforces_budgets(self):
        with self.request('/') as page:
            self.assertIn(b'data-public-desk', page.read())
            self.assertIsNone(page.headers.get('WWW-Authenticate'))

        def complete_run(jobs, target, *args):
            self.assertEqual(target, 'TEST')
            jobs.output.mkdir(exist_ok=True)
            synthetic_run(jobs.output)
            return jobs.latest()['id']

        with patch.object(Jobs, 'launch', autospec=True, side_effect=complete_run):
            self.assert_status(403, '/api/run', data={'target': 'TEST'})
            first, first_cookie = self.launch()
            second, second_cookie = self.launch()
            self.assertNotEqual(first_cookie, second_cookie)
            self.assert_status(404, f'/api/review/{first}', cookie=second_cookie)
            self.assert_status(404, f'/api/status/{second}')
            with self.request(f'/api/review/{first}', cookie=first_cookie) as response:
                review = json.load(response)
            with self.request(f'/api/review/{first}', cookie=first_cookie, origin=self.origin,
                              data={'action': 'save', 'revision': review['revision'], 'decision': review['decision']}) as response:
                self.assertIn('revision', json.load(response))
            self.assert_status(429, '/api/run', data={'target': 'TEST'}, origin=self.origin)
            self.assert_status(429, '/api/assumptions', cookie=first_cookie, origin=self.origin,
                               data={'ticker': 'TEST', 'message': 'Use 9% WACC'})
