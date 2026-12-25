# Contributing to ForexFactory Discord Alerts

Issues and pull requests are welcome.

## Before you start

- Open an issue describing the change (feed parsing, alert scheduling, Discord
  commands/embeds, or timezone handling).
- Keep pull requests focused; avoid unrelated reformatting.
- The bot must remain useful without privileged Discord intents. Any feature
  that needs one should be opt-in and documented.
- Be considerate of the ForexFactory endpoints: keep refresh intervals
  reasonable and cache responses.

## Development

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Preview the feed without a Discord token:
python bot.py --preview --hours 72 --impact high
python bot.py --preview --pair EURUSD --impact medium
```

For interactive testing, create a test Discord server and application, put its
token in `.env`, set `GUILD_ID` for instant command sync, and start with
`python bot.py`. Never test with a production token or channel in this
repository.

## House rules

- **Never commit tokens, webhook URLs, server/channel IDs, personal paths or
  personal data.** Use synthetic placeholders in docs and examples.
- Do not commit `.env`, `data/`, `.venv/`, `__pycache__/` or logs.
- Document new or changed environment variables in `.env.example` and the
  README configuration table.
- Add or update tests for parser and scheduling changes when practical, and
  include manual verification steps in the PR.
- By contributing you agree that your contribution is licensed under the MIT
  License in this repository.
