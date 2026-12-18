import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import activator

FUTURE = {'referred_by': None, 'redeemable_until': '2999-01-01T00:00:00Z'}
USED = {'referred_by': 'owner', 'redeemable_until': None}


class FakeAPI:
    def __init__(self, referrals=None, redeem_errors=None):
        self.referrals = list(referrals or [FUTURE])
        self.redeem_errors = list(redeem_errors or [])
        self.codes = []

    def profile(self, token):
        return {'id': '123', 'name': 'Player'}

    def login(self, token, profile):
        return 'plus-token'

    def referral(self, token):
        return self.referrals.pop(0)

    def redeem(self, token, code):
        self.codes.append(code)
        if self.redeem_errors:
            error = self.redeem_errors.pop(0)
            if error:
                raise error
        return {'player': 'owner'}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'state.json'
        self.state = {}
        self.output = []

    def run_cli(self, api, answers, tokens=('secret',)):
        answers = iter(answers)
        return activator.run(tokens, api, self.state, self.path, lambda _: next(answers), self.output.append)

    def test_success_persists_no_secrets_and_deduplicates(self):
        api = FakeAPI()
        result = self.run_cli(api, ['CODE'], ('secret', 'secret', 'other-token'))
        self.assertEqual(result['redeemed'], 1)
        self.assertEqual(result['skipped'], 2)
        stored = self.path.read_text()
        self.assertNotIn('secret', stored)
        self.assertNotIn('CODE', stored)
        self.assertEqual(json.loads(stored)['123']['status'], 'redeemed')
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_invalid_code_can_retry(self):
        api = FakeAPI([FUTURE, FUTURE], [activator.RequestError(404), None])
        result = self.run_cli(api, ['BAD', 'GOOD'])
        self.assertEqual(api.codes, ['BAD', 'GOOD'])
        self.assertEqual(result['redeemed'], 1)

    def test_lost_response_confirms_redemption(self):
        api = FakeAPI([FUTURE, USED], [activator.RequestError()])
        result = self.run_cli(api, ['CODE'])
        self.assertEqual(result['redeemed'], 1)
        self.assertEqual(self.state['123']['status'], 'redeemed')

    def test_lost_response_and_failed_check_preserves_pending(self):
        api = FakeAPI([FUTURE], [activator.RequestError()])
        def referral(token):
            if api.referrals:
                return api.referrals.pop(0)
            raise activator.RequestError()
        api.referral = referral
        result = self.run_cli(api, ['CODE'])
        self.assertEqual(result['errors'], 1)
        self.assertEqual(activator.load_state(self.path)['123']['status'], 'pending')

    def test_already_redeemed_no_prompt(self):
        result = self.run_cli(FakeAPI([USED]), [])
        self.assertEqual(result['ineligible'], 1)
        self.assertEqual(self.state['123']['status'], 'redeemed')

    def test_no_login_or_expired_is_ineligible(self):
        for deadline in (None, '2000-01-01T00:00:00Z'):
            self.assertEqual(activator.eligibility({'referred_by': None, 'redeemable_until': deadline}), 'ineligible')

    def test_pending_account_rechecked_before_retry(self):
        self.state['123'] = {'name': 'Player', 'status': 'pending'}
        result = self.run_cli(FakeAPI([USED]), [])
        self.assertEqual(result['ineligible'], 1)
        self.assertEqual(self.state['123']['status'], 'redeemed')


class RequestTests(unittest.TestCase):
    def test_login_request_sequence(self):
        api = activator.API()
        with patch.object(api, 'request', side_effect=[None, {'token': 'backend'}]) as request:
            with patch('activator.secrets.token_hex', return_value='random-id'):
                self.assertEqual(api.login('minecraft-token', {'id': 'abc', 'name': 'Name'}), 'backend')
        self.assertEqual(request.call_args_list[0].kwargs['body'], {'accessToken': 'minecraft-token', 'selectedProfile': 'abc', 'serverId': 'random-id'})
        self.assertEqual(request.call_args_list[1].args[1], 'https://plus.polyfrost.org/account/login?username=Name&server_id=random-id')

    def test_rejects_insecure_backend(self):
        with self.assertRaises(ValueError):
            activator.API('http://example.com')

    def test_redeem_payload_and_bearer(self):
        api = activator.API()
        with patch.object(api, 'request', return_value={'player': 'uuid'}) as request:
            api.redeem('auth', 'CODE')
        request.assert_called_once_with('POST', 'https://plus.polyfrost.org/v1/social/referral/redeem', token='auth', body={'code': 'CODE'})


if __name__ == '__main__':
    unittest.main()
