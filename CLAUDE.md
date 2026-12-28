# Rules for working on Pulse

This repository is **public**. The owner's standing rule: keep private information out of it, always.

- Never commit personal details: real names, email addresses, home or Tailscale addresses, Wi-Fi names,
  usernames or home-folder paths, serial numbers, MAC addresses, photos or screenshots of real data.
- Never commit secrets: API keys, tokens, passwords, private keys, Home Assistant keys, `.env` files.
- Commits must use a GitHub `noreply` address as author and committer. Never a personal email.
- Examples in code and tests use made-up values (`example.com`, `192.168.1.1`, `tail1234.ts.net`).
- Before pushing, check the diff for the above. The **Privacy check** workflow also blocks it.
- Don't put other apps in this repository; Pulse only.

## Releasing
Change `VERSION` in `pulse/__init__.py` and merge to `main`; the Release workflow builds `pulse-<version>.run`
and publishes it. Installed copies show an update banner.

## Tests
    python3 -m unittest discover -s tests
