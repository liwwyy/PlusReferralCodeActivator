#!/usr/bin/env python3
"""Redeem PolyPlus friend referrals using Minecraft Java access tokens."""
import argparse
import json
import os
import secrets
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

PROFILE_URL = 'https://api.minecraftservices.com/minecraft/profile'
JOIN_URL = 'https://sessionserver.mojang.com/session/minecraft/join'
DEFAULT_BASE = 'https://plus.polyfrost.org'


class RequestError(Exception):
    def __init__(self, status=None, retry_after=None):
        self.status = status
        self.retry_after = retry_after
        super().__init__(f'HTTP {status}' if status else 'network or response error')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class API:
    def __init__(self, base=DEFAULT_BASE):
        parsed = urllib.parse.urlsplit(base)
        if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('Backend URL must be an HTTPS URL without credentials, query, or fragment')
        self.base = base.rstrip('/')
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, method, url, token=None, body=None):
        headers = {'Accept': 'application/json', 'User-Agent': 'PlusReferralCodeActivator/1.0'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        data = None
        if body is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=20) as response:
                raw = response.read()
                if not raw:
                    return None
                result = json.loads(raw)
                if not isinstance(result, dict):
                    raise ValueError('Expected an object')
                return result
        except urllib.error.HTTPError as exc:
            raise RequestError(exc.code, exc.headers.get('Retry-After')) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, UnicodeError):
            raise RequestError() from None

    def profile(self, token):
        data = self.request('GET', PROFILE_URL, token=token)
        try:
            return {'id': uuid.UUID(data['id']).hex, 'name': data['name']}
        except (TypeError, KeyError, ValueError, AttributeError):
            raise RequestError() from None

    def login(self, token, profile):
        server_id = secrets.token_hex(16)
        self.request('POST', JOIN_URL, body={'accessToken': token, 'selectedProfile': profile['id'], 'serverId': server_id})
        query = urllib.parse.urlencode({'username': profile['name'], 'server_id': server_id})
        data = self.request('POST', self.base + '/account/login?' + query)
        if not data or not isinstance(data.get('token'), str) or not data['token']:
            raise RequestError()
        return data['token']

    def referral(self, token):
        data = self.request('GET', self.base + '/v1/social/referral', token=token)
        if not data or 'referred_by' not in data or 'redeemable_until' not in data:
            raise RequestError()
        return data

    def redeem(self, token, code):
        data = self.request('POST', self.base + '/v1/social/referral/redeem', token=token, body={'code': code})
        if not data or not data.get('player'):
            raise RequestError()
        return data


def load_state(path):
    try:
        with path.open(encoding='utf-8') as f:
            state = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict) or any(not isinstance(v, dict) or v.get('status') not in ('redeemed', 'pending') for v in state.values()):
        raise ValueError('Invalid state file')
    return state


def save_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.referral-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(state, f, indent=2, sort_keys=True)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def eligibility(info):
    if info['referred_by'] is not None:
        return 'redeemed'
    deadline = info['redeemable_until']
    if deadline is None:
        return 'ineligible'
    try:
        parsed = datetime.fromisoformat(deadline.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            raise ValueError('Missing timezone')
        return 'eligible' if parsed > datetime.now(timezone.utc) else 'ineligible'
    except (ValueError, AttributeError, TypeError):
        raise RequestError() from None


def describe_error(exc):
    if exc.status in (401, 403):
        return f'HTTP {exc.status}: authentication failed or access denied'
    if exc.status == 429 or (exc.status == 503 and exc.retry_after):
        return f'rate limited' + (f'; retry after {exc.retry_after}' if exc.retry_after else '; try again later')
    return str(exc)


def run(tokens, api, state, state_path, prompt=input, out=print, should_stop=lambda: False):
    counts = {'redeemed': 0, 'ineligible': 0, 'errors': 0, 'skipped': 0}
    seen_tokens, seen_accounts = set(), set()
    for token in tokens:
        if should_stop():
            break
        token = token.strip()
        if not token:
            continue
        if token in seen_tokens:
            counts['skipped'] += 1
            continue
        seen_tokens.add(token)
        try:
            profile = api.profile(token)
            account, name = profile['id'], profile['name']
            if account in seen_accounts:
                counts['skipped'] += 1
                continue
            seen_accounts.add(account)
            if state.get(account, {}).get('status') == 'redeemed':
                out(f'{name}: already recorded as redeemed; skipped.')
                counts['skipped'] += 1
                continue
            auth = api.login(token, profile)
            info = api.referral(auth)
            status = eligibility(info)
            if status == 'redeemed':
                state[account] = {'name': name, 'status': 'redeemed'}
                save_state(state_path, state)
                out(f'{name}: already redeemed a referral.')
                counts['ineligible'] += 1
                continue
            if status == 'ineligible':
                out(f'{name}: not eligible (no recorded first login or redemption window closed).')
                counts['ineligible'] += 1
                continue
            if state.get(account, {}).get('status') == 'pending':
                out(f'{name}: previous request did not redeem a code; safe to retry.')
                del state[account]
                save_state(state_path, state)
            out(f"{name}: eligible until {info['redeemable_until']}.")
            while True:
                try:
                    code = prompt('Referral code (or /skip, /quit): ').strip()
                except EOFError:
                    out('Input closed; stopping.')
                    return counts
                if code.lower() == '/quit':
                    return counts
                if code.lower() == '/skip':
                    counts['skipped'] += 1
                    break
                if not code:
                    out('Enter a referral code.')
                    continue
                state[account] = {'name': name, 'status': 'pending'}
                save_state(state_path, state)
                try:
                    api.redeem(auth, code)
                except RequestError as exc:
                    # A failed response or connection may conceal a committed redemption.
                    try:
                        after = eligibility(api.referral(auth))
                    except RequestError:
                        out(f'{name}: redemption outcome unknown; retry this account later.')
                        counts['errors'] += 1
                        break
                    if after == 'redeemed':
                        state[account] = {'name': name, 'status': 'redeemed'}
                        save_state(state_path, state)
                        out(f'{name}: redemption confirmed by eligibility check.')
                        counts['redeemed'] += 1
                        break
                    if after != 'eligible':
                        del state[account]
                        save_state(state_path, state)
                        out(f'{name}: no longer eligible.')
                        counts['ineligible'] += 1
                        break
                    del state[account]
                    save_state(state_path, state)
                    if exc.status == 404:
                        out('Referral code was not found; try another code.')
                        continue
                    out(f'{name}: redemption failed ({describe_error(exc)}); try again later.')
                    counts['errors'] += 1
                    break
                state[account] = {'name': name, 'status': 'redeemed'}
                save_state(state_path, state)
                out(f'{name}: referral redeemed.')
                counts['redeemed'] += 1
                break
        except RequestError as exc:
            out(f'Account could not be processed: {describe_error(exc)}.')
            counts['errors'] += 1
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tokens', required=True, type=Path, help='Text file containing one Minecraft Java access token per line')
    parser.add_argument('--state', type=Path, default=Path('referral-state.json'), help='Local state file (default: referral-state.json)')
    parser.add_argument('--base-url', default=DEFAULT_BASE, help='HTTPS PolyPlus backend URL')
    args = parser.parse_args(argv)
    try:
        if args.tokens.resolve() == args.state.resolve():
            raise ValueError('Token and state files must be different')
        tokens = args.tokens.read_text(encoding='utf-8').splitlines()
        state = load_state(args.state)
        counts = run(tokens, API(args.base_url), state, args.state)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('\nStopped.')
        return 130
    print('Summary: ' + ', '.join(f'{k}: {v}' for k, v in counts.items()))
    return 1 if counts['errors'] else 0


if __name__ == '__main__':
    sys.exit(main())
