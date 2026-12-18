# PolyPlus referral activator

A Python 3.9+ CLI for redeeming PolyPlus friend referral codes with Minecraft Java Edition access tokens. It uses only the Python standard library.

## Usage

Put one **Minecraft Java access token** per line in a private text file, then run:

```sh
python3 activator.py --tokens tokens.txt
```

For each eligible account, enter a referral code, `/skip`, or `/quit`. The code owner becomes a friend when redemption succeeds. Only one code can be redeemed per account; the server also requires an active redemption window after the account's first in-game login.

The CLI keeps `referral-state.json` in the current directory, recording account UUIDs, names, and redemption status, but no tokens or referral codes. Use `--state PATH` to choose a different location. Keep the token file private and use only accounts you are authorized to access. Tokens expire; obtain replacements through your normal Minecraft authentication flow. The tool does not log in to Microsoft or refresh tokens.

`--base-url` selects a different HTTPS backend (default: `https://plus.polyfrost.org`). Only use a backend you trust: it receives the session proof and PolyPlus bearer token. The CLI does not follow HTTP redirects. It does not rewrite the token file. The state file is written atomically with restrictive permissions; avoid running multiple copies against the same state file simultaneously.

If a redemption response is lost, the next run checks server eligibility before any retry. Rate limits are reported and processing continues without automatic retries. Exit status is 0 when processing completes without request errors, 1 for errors, and 130 on interruption.

## Tests

```sh
python3 -m unittest discover -s tests -v
```
