#!/usr/bin/env python3
"""Local PolyPlus dashboard, intended for access through Tailscale Serve."""
import argparse
import collections
import getpass
import hmac
import json
import os
import queue
import secrets
import tempfile
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import activator

MAX_UPLOAD = 1024 * 1024
SESSION_SECONDS = 12 * 60 * 60


class Dashboard:
    def __init__(self, token_path, state_path, password, api_factory=activator.API):
        if token_path.resolve() == state_path.resolve():
            raise ValueError('Token and state files must be different')
        self.token_path, self.state_path = token_path, state_path
        self.password = password
        self.api_factory = api_factory
        self.lock = threading.RLock()
        self.session = None
        self.session_expiry = 0
        self.login_attempts = collections.deque()
        self.thread = None
        self.stop = threading.Event()
        self.responses = queue.Queue(maxsize=1)
        self.waiting = False
        self.messages = collections.deque(maxlen=100)
        self.summary = None
        self.error = None

    def login(self, password):
        with self.lock:
            now = time.monotonic()
            while self.login_attempts and now - self.login_attempts[0] > 60:
                self.login_attempts.popleft()
            if len(self.login_attempts) >= 5:
                return None
            if not hmac.compare_digest(password.encode(), self.password.encode()):
                self.login_attempts.append(now)
                return None
            self.login_attempts.clear()
            self.session = secrets.token_urlsafe(32)
            self.csrf = secrets.token_urlsafe(32)
            self.session_expiry = now + SESSION_SECONDS
            return self.session

    def authorized(self, session):
        with self.lock:
            return bool(session and self.session and time.monotonic() < self.session_expiry and hmac.compare_digest(session, self.session))

    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def upload(self, raw):
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeError:
            raise ValueError('The file must be UTF-8 text') from None
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines or any(len(line) > 16384 or any(c.isspace() or not c.isprintable() for c in line) for line in lines):
            raise ValueError('Use a text file with one token per line and no spaces')
        with self.lock:
            if self.active():
                raise RuntimeError('Stop the current run before replacing tokens')
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix='.tokens-', dir=self.token_path.parent)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as file:
                    file.write('\n'.join(lines) + '\n')
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temporary, self.token_path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return len(lines)

    def delete(self):
        with self.lock:
            if self.active():
                raise RuntimeError('Stop the current run before deleting tokens')
            self.token_path.unlink(missing_ok=True)

    def status(self):
        with self.lock:
            try:
                count = sum(bool(line.strip()) for line in self.token_path.read_text(encoding='utf-8').splitlines())
            except FileNotFoundError:
                count = 0
            return {'active': self.active(), 'waiting': self.waiting, 'token_count': count,
                    'messages': list(self.messages), 'summary': self.summary, 'error': self.error}

    def start(self):
        with self.lock:
            if self.active():
                raise RuntimeError('A run is already active')
            tokens = self.token_path.read_text(encoding='utf-8').splitlines()
            if not any(line.strip() for line in tokens):
                raise ValueError('Upload a token file first')
            state = activator.load_state(self.state_path)
            self.stop.clear()
            self.responses = queue.Queue(maxsize=1)
            self.messages.clear()
            self.summary = self.error = None
            self.thread = threading.Thread(target=self.work, args=(tokens, state), daemon=True)
            self.thread.start()

    def work(self, tokens, state):
        def output(message):
            with self.lock:
                self.messages.append(message)

        def prompt(_):
            with self.lock:
                self.waiting = True
            try:
                while not self.stop.is_set():
                    try:
                        return self.responses.get(timeout=0.25)
                    except queue.Empty:
                        continue
                return '/quit'
            finally:
                with self.lock:
                    self.waiting = False

        try:
            summary = activator.run(tokens, self.api_factory(), state, self.state_path,
                                    prompt=prompt, out=output, should_stop=self.stop.is_set)
            with self.lock:
                self.summary = summary
                if self.stop.is_set():
                    self.messages.append('Run stopped.')
        except Exception:
            with self.lock:
                self.error = 'The run stopped unexpectedly. Check the local configuration and state file.'
        finally:
            with self.lock:
                self.waiting = False

    def answer(self, answer):
        with self.lock:
            if not self.active() or not self.waiting or self.stop.is_set():
                raise RuntimeError('The run is not waiting for a code')
            if not isinstance(answer, str) or not answer.strip() or len(answer) > 128:
                raise ValueError('Enter a referral code')
            answer = answer.strip()
            if answer.startswith('/') and answer != '/skip':
                raise ValueError('Invalid referral code')
            try:
                self.responses.put_nowait(answer)
                self.waiting = False
            except queue.Full:
                raise RuntimeError('A response is already queued') from None

    def shutdown_run(self):
        with self.lock:
            if not self.active():
                raise RuntimeError('No run is active')
            self.stop.set()


class Handler(BaseHTTPRequestHandler):
    server_version = 'ReferralDashboard'
    def log_message(self, format, *args):
        pass

    @property
    def app(self):
        return self.server.app

    def send_data(self, status, data, content_type='application/json', extra=()):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def session_id(self):
        try:
            jar = cookies.SimpleCookie(self.headers.get('Cookie', ''))
            return jar['session'].value if 'session' in jar else None
        except cookies.CookieError:
            return None

    def same_origin(self):
        origin = self.headers.get('Origin', '')
        try:
            parsed = urlsplit(origin)
            host = parsed.hostname or ''
            allowed = (parsed.scheme == 'https' and host.endswith('.ts.net')) or (parsed.scheme == 'http' and host in ('localhost', '127.0.0.1'))
            return allowed and parsed.netloc == self.headers.get('Host') and not parsed.path
        except ValueError:
            return False

    def do_GET(self):
        if self.path == '/':
            self.send_data(200, (Path(__file__).parent / 'web' / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        elif self.path in ('/app.js', '/style.css'):
            name = self.path[1:]
            self.send_data(200, (Path(__file__).parent / 'web' / name).read_bytes(), 'text/javascript; charset=utf-8' if name.endswith('.js') else 'text/css; charset=utf-8')
        elif self.path == '/api/status' and self.app.authorized(self.session_id()):
            status = self.app.status()
            status['csrf'] = self.app.csrf
            self.send_data(200, status)
        else:
            self.send_data(401 if self.path == '/api/status' else 404, {'error': 'Unauthorized' if self.path == '/api/status' else 'Not found'})

    def do_POST(self):
        if not self.same_origin():
            self.send_data(403, {'error': 'Invalid origin'})
            return
        try:
            length = int(self.headers.get('Content-Length', '-1'))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_UPLOAD:
            self.send_data(413, {'error': 'Request is too large or has no length'})
            return
        if self.path != '/api/login':
            if not self.app.authorized(self.session_id()):
                self.send_data(401, {'error': 'Please sign in'})
                return
            if not hmac.compare_digest(self.headers.get('X-CSRF-Token', ''), self.app.csrf):
                self.send_data(403, {'error': 'Invalid request token'})
                return
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError('Incomplete request')
            if self.path == '/api/upload':
                self.send_data(200, {'count': self.app.upload(raw)})
                return
            data = json.loads(raw or b'{}')
            if not isinstance(data, dict):
                raise ValueError('Invalid request')
            if self.path == '/api/login':
                password = data.get('password')
                if not isinstance(password, str) or len(password) > 1024:
                    raise ValueError('Invalid password')
                session = self.app.login(password)
                if not session:
                    self.send_data(401, {'error': 'Sign-in failed or temporarily rate limited'})
                    return
                self.send_data(200, {'ok': True}, extra=[('Set-Cookie', f'session={session}; HttpOnly; Secure; SameSite=Strict; Path=/; Max-Age={SESSION_SECONDS}')])
            elif self.path == '/api/start':
                self.app.start()
                self.send_data(200, {'ok': True})
            elif self.path == '/api/answer':
                self.app.answer(data.get('answer'))
                self.send_data(200, {'ok': True})
            elif self.path == '/api/stop':
                self.app.shutdown_run()
                self.send_data(200, {'ok': True})
            elif self.path == '/api/delete':
                self.app.delete()
                self.send_data(200, {'ok': True})
            elif self.path == '/api/logout':
                with self.app.lock:
                    self.app.session = None
                self.send_data(200, {'ok': True}, extra=[('Set-Cookie', 'session=; HttpOnly; Secure; SameSite=Strict; Path=/; Max-Age=0')])
            else:
                self.send_data(404, {'error': 'Not found'})
        except (ValueError, RuntimeError, OSError) as exc:
            message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else 'Local file operation failed'
            self.send_data(400, {'error': message})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--tokens', type=Path, default=Path('dashboard-tokens.txt'))
    parser.add_argument('--state', type=Path, default=Path('referral-state.json'))
    args = parser.parse_args()
    password = getpass.getpass('Choose a dashboard password (at least 12 characters): ')
    if len(password) < 12:
        parser.error('Password must contain at least 12 characters')
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.app = Dashboard(args.tokens, args.state, password)
    print(f'Listening on 127.0.0.1:{server.server_port}. Use Tailscale Serve for HTTPS access.')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopping.')
    finally:
        server.app.stop.set()
        if server.app.thread:
            server.app.thread.join()
        server.server_close()


if __name__ == '__main__':
    main()
