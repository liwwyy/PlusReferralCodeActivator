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

## Phone dashboard

The dashboard runs on the computer holding your tokens. The computer must stay awake and connected; your phone can disconnect and reconnect while a run is in progress. Python 3.9 or later is required. The dashboard and CLI share the same redemption state; do not run them at the same time against the same state file.

1. Install and sign in to Tailscale on both the computer and phone. Restrict access to the computer using your tailnet's access rules.
2. On the computer, update the project and run:

   ```sh
   python3 dashboard.py
   ```

   Choose a strong dashboard password when prompted. It is kept only in memory and must be entered again when the server restarts. Keep this process running. The server binds only to `127.0.0.1:8765`.
3. In another terminal on the computer, run:

   ```sh
   tailscale serve 8765
   ```

   Follow any HTTPS setup prompts and open the HTTPS address it prints on your phone with Tailscale connected. Tailscale Serve is private to your tailnet; do not use Funnel or expose the dashboard to the public internet. See the [Tailscale Serve documentation](https://tailscale.com/docs/features/tailscale-serve).
4. Sign in, choose a UTF-8 text file containing one Minecraft Java access token per line, and select **Upload file**. Uploading replaces the previous dashboard token file. Start the run, then enter a referral code or skip each eligible account. The status page updates automatically.

Uploaded tokens are saved to `dashboard-tokens.txt` with owner-only permissions and are never displayed in the dashboard or written to activity messages. The upload limit is 1 MiB. Use **Delete file** to remove the uploaded file after the run; this does not reset redemption state. The dashboard can be configured with `--tokens`, `--state`, and `--port`. The password and login session are reset on restart. Stopping a run waits for an in-flight network request to finish, and a lost redemption response is checked against the backend before a later retry.

Dashboard actions require sign-in, a session cookie, and a same-origin request token. HTTPS is supplied by Tailscale Serve, not the Python server; access it through the Tailscale HTTPS address. Do not run multiple dashboard or CLI processes with the same token or state files.
