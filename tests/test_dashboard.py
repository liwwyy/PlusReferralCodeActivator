import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

import dashboard
from test_activator import FakeAPI


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.app = dashboard.Dashboard(root / 'tokens', root / 'state', 'long secure password', lambda: FakeAPI())
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), dashboard.Handler)
        self.server.app = self.app
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.host = '127.0.0.1:' + str(self.server.server_port)
        self.cookie = None
        self.csrf = ''

    def close(self):
        self.app.stop.set()
        if self.app.thread:
            self.app.thread.join(timeout=3)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, method, path, body=None, origin=True, csrf=True):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        headers = {'Host': self.host}
        if origin:
            headers['Origin'] = 'http://' + self.host
        if self.cookie:
            headers['Cookie'] = self.cookie
        if csrf:
            headers['X-CSRF-Token'] = self.csrf
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        data = response.read()
        result = response.status, dict(response.getheaders()), json.loads(data)
        conn.close()
        return result

    def login(self):
        status, headers, _ = self.request('POST', '/api/login', {'password': 'long secure password'})
        self.assertEqual(status, 200)
        self.cookie = headers['Set-Cookie'].split(';')[0]
        status, _, data = self.request('GET', '/api/status')
        self.csrf = data['csrf']

    def test_auth_csrf_and_origin(self):
        self.assertEqual(self.request('GET', '/api/status')[0], 401)
        self.assertEqual(self.request('POST', '/api/login', {'password': 'long secure password'}, origin=False)[0], 403)
        self.login()
        self.assertEqual(self.request('POST', '/api/upload', b'secret', csrf=False)[0], 403)
        self.assertEqual(self.request('POST', '/api/upload', b'secret', origin=False)[0], 403)
        self.assertFalse(self.app.token_path.exists())

    def test_upload_replace_delete_private(self):
        self.login()
        status, _, result = self.request('POST', '/api/upload', b'first\nsecond\n')
        self.assertEqual((status, result['count']), (200, 2))
        self.assertEqual(self.app.token_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.request('POST', '/api/upload', b'bad token')[0], 400)
        self.assertEqual(self.app.token_path.read_text(), 'first\nsecond\n')
        self.assertEqual(self.request('POST', '/api/upload', b'new')[0], 200)
        self.assertEqual(self.request('POST', '/api/delete', {})[0], 200)
        self.assertFalse(self.app.token_path.exists())

    def test_start_answer_and_single_session(self):
        self.login()
        self.request('POST', '/api/upload', b'secret')
        self.assertEqual(self.request('POST', '/api/start', {})[0], 200)
        for _ in range(100):
            if self.app.waiting:
                break
            threading.Event().wait(.01)
        self.assertTrue(self.app.waiting)
        self.assertEqual(self.request('POST', '/api/start', {})[0], 400)
        self.assertEqual(self.request('POST', '/api/delete', {})[0], 400)
        self.assertEqual(self.request('POST', '/api/answer', {'answer': 'code'})[0], 200)
        self.app.thread.join(3)
        self.assertEqual(self.app.summary['redeemed'], 1)
        self.assertNotIn('secret', self.app.state_path.read_text())

    def test_stop_while_waiting(self):
        self.app.upload(b'secret')
        self.app.start()
        for _ in range(100):
            if self.app.waiting:
                break
            threading.Event().wait(.01)
        self.app.shutdown_run()
        self.app.thread.join(3)
        self.assertFalse(self.app.active())
        self.assertIn('Run stopped.', self.app.messages)


if __name__ == '__main__':
    unittest.main()
