# ForexFactory Discord Alerts

[![Python](https://img.shields.io/badge/Python-3.10%2B-0b8f75?style=for-the-badge&logo=python&logoColor=white)](#requirements)
[![Discord](https://img.shields.io/badge/Discord-Slash_commands-04120e?style=for-the-badge&logo=discord&logoColor=white)](#discord-commands)
[![Data](https://img.shields.io/badge/Data-ForexFactory_calendar-15c8a0?style=for-the-badge)](#how-it-works)
[![License](https://img.shields.io/badge/License-MIT-15c8a0?style=for-the-badge)](LICENSE)

**A self-hosted Discord bot that posts economic calendar alerts for forex pairs.** It sends pre-event reminders, a release alert at T-0, a post-release summary comparing actual vs forecast, daily and weekly digests, and on-demand slash commands for any day or week — all rendered in each Discord member's own local timezone.

Built and maintained by [SysmaTrades](https://sysmatrades.github.io).

> **Disclaimer:** Economic calendar data is provided by ForexFactory for information only. The bot's better/worse labels are rule-of-thumb comparisons, not market analysis or trading signals. Trading involves substantial risk. This project is not affiliated with ForexFactory or Discord.

---

## Features

- **Pre-event reminders** at configurable offsets (for example 60 and 15 minutes before high-impact events).
- **Release alert at T-0**, the moment the event is scheduled.
- **Post-release summary** comparing the actual value with the forecast.
- **Daily digest** at a time you choose, plus a **weekly week-ahead digest** on a chosen weekday and time.
- **On-demand slash commands** (`/calendar`, `/next`, `/week`, `/pairs`) filtered by pair, currencies and impact.
- **Per-server configuration** with `/setup`: channel, currencies, impact threshold, reminder offsets, digest times, timezone and release toggles.
- **No privileged intents required** for slash commands.
- **Persistent state** in `data/` so restarts do not repeat already delivered alerts.
- **Localized timestamps**: every alert uses Discord timestamps, so each member sees it in their own timezone.

---

## How it works

```text
ForexFactory JSON feed ──▶ calendar_source.py ──▶ bot.py scheduler ──▶ Discord channel
        │                       │                     │
        │                       └─ HTML fallback      ├─ /setup, /calendar, /next, /week
        │                          (html_parser.py)   └─ digests, reminders, releases, summaries
        └─ cached per FEED_TTL_SECONDS

config.py ─▶ per-server settings + alert state in data/
```

- **Primary source:** the ForexFactory weekly JSON feed (`nfs.faireconomy.media`).
- **Fallback:** when a date is outside the weekly feed (for example next week's
  events for `/week`), `html_parser.py` parses the public ForexFactory HTML
  calendar with BeautifulSoup. It needs no pandas or native build tools.
- **Actual values:** the weekly JSON feed does not include released actual values.
  Post-release summaries fetch the actual from the HTML calendar.

---

## Requirements

- **Python 3.10+** (tested on 3.12 and 3.14). Dependencies ship as wheels; no compiler is needed.
- A Discord application with a bot token.
- Outbound internet access to the ForexFactory calendar endpoints.

---

## 1. Create the Discord bot

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) → **New Application**.
2. Open **Bot** → **Reset Token** and copy the token. No privileged intents are required.
3. Open **OAuth2 → URL Generator**:
   - Scopes: `bot`, `applications.commands`
   - Bot permissions: `View Channels`, `Send Messages`, `Embed Links`
4. Open the generated URL and invite the bot to your server.

---

## 2. Configure

Clone the repository and copy the example environment file:

```bash
git clone https://github.com/sysmatrades/forexfactory-discord-alerts.git
cd forexfactory-discord-alerts
cp .env.example .env
```

On Windows PowerShell use `Copy-Item .env.example .env` or open the folder and copy the file manually.

Set at least:

```env
DISCORD_TOKEN=your-bot-token-here
# Optional: sync slash commands to one server instantly during development
GUILD_ID=your-server-id
```

Everything else in `.env.example` is optional and provides defaults for servers
that have not run `/setup` yet. Never commit `.env`.

---

## 3. Install and run

### Windows

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python bot.py
```

Or double-click `run.bat` after creating the virtual environment.

### Linux / macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python bot.py
```

Or without activating the virtual environment:

```bash
.venv/bin/python bot.py
```

### Test the data feed without a Discord token

```bash
# Linux / macOS
.venv/bin/python bot.py --preview --hours 72 --impact high
.venv/bin/python bot.py --preview --pair EURUSD --impact medium
```

```powershell
# Windows
.venv\Scripts\python bot.py --preview --hours 72 --impact high
.venv\Scripts\python bot.py --preview --pair EURUSD --impact medium
```

---

## 4. Configure alerts in Discord

Inside your Discord server:

```text
/setup channel:#alerts timezone:America/New_York currencies:EUR,USD,GBP,JPY impact:High digest:08:00 weekly:22:00 weekly_day:Sun reminders:60,15
```

All options are optional. Run `/setup` with no options (or `/settings`) to see
the current configuration. Release alerts and release summaries are enabled by
default. Requires **Manage Server**.

Preview the three message types with `/test` (all of them) or individually, for
example `/test kind:release` or `/test kind:summary`.

---

## Discord commands

| Command | What it does |
| --- | --- |
| `/calendar [date] [pair] [currencies] [impact]` | Events for one day. `date` accepts `YYYY-MM-DD`, `today`, `tomorrow`. |
| `/next [hours] [pair] [currencies] [impact]` | Upcoming events, up to 168 hours ahead. |
| `/week [pair] [currencies] [impact]` | The next seven days. |
| `/pairs` | List supported majors/crosses and explain pair filtering. |
| `/settings` | Show this server's alert configuration (ephemeral). |
| `/setup ...` | Change channel, currencies, impact threshold, daily/weekly digest times, reminders, timezone, release alert/summary toggles and enabled state. Requires **Manage Server**. |
| `/test [kind]` | Send a test message to the configured channel. `kind` can be `all`, `reminder`, `release` or `summary`. |

### Pair filtering

`pair:EURUSD` matches **both** currencies, so you see every EUR and USD event.
Any six-letter pair works: `GBPJPY`, `USDTRY`, `EUR/USD`, etc. To filter by
currency directly, use `currencies:USD,EUR` or `currencies:all`.

`/calendar`, `/next` and `/week` default to the watch list saved with
`/setup currencies:...` when no `pair` or `currencies` argument is given, so the
on-demand views match the alerts. Pass `currencies:all` (or an explicit `pair`)
to see every currency for that one command.

---

## Alert behaviour

- The bot checks the calendar every 10 seconds and refreshes the feed every 10 minutes (`FEED_TTL_SECONDS`).
- **Reminders** fire at the configured offsets before the event (`15,60` by default).
- **Release alerts** fire at `T-0`, within a 90-second window after the event time. Toggle them with `/setup release_alerts:false`.
- **Release summaries** are sent `RELEASE_SUMMARY_DELAY_SECONDS` after the event (30 seconds by default). The bot scrapes the event page for the actual value, compares it with the forecast, and labels the result as better/worse than expected. It retries for up to `RELEASE_SUMMARY_MAX_WAIT_SECONDS` (15 minutes) if the actual is not published yet, then skips that event. Toggle with `/setup release_summary:false`.
- The better/worse direction is a **heuristic**: for indicators such as unemployment or jobless claims, a lower reading is treated as better; otherwise a higher reading is treated as better. It is a summary, not trading advice.
- All alert types use the same currency/impact filter.
- Sent alerts and summaries are recorded in `data/state.json`, so restarting the bot will not repeat messages that were already delivered.
- The daily digest is scheduled in the server's configured timezone, but the times inside the embed render in each member's own timezone. A digest at or after 18:00 local time previews **tomorrow**; an earlier digest covers **today**.
- The weekly digest posts the next seven days on the configured weekday (Sunday by default). It only includes events that are still ahead and uses the same currency/impact filter. Set it with `/setup weekly:22:00 weekly_day:Sun`, or disable it with `weekly:off`.

---

## Running the bot long-term on Linux

Use a `systemd` service so the bot starts on boot and restarts after crashes.

```bash
sudo tee /etc/systemd/system/forexfactory-alerts.service > /dev/null <<'EOF'
[Unit]
Description=ForexFactory Discord Alerts
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=YOUR_USER
WorkingDirectory=/home/YOUR_USER/forexfactory-discord-alerts
ExecStart=/home/YOUR_USER/forexfactory-discord-alerts/.venv/bin/python bot.py
Restart=on-failure
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now forexfactory-alerts
sudo systemctl status forexfactory-alerts
```

Replace `YOUR_USER` with your Linux username and adjust the paths if you cloned
the repository somewhere else. Useful commands:

```bash
journalctl -u forexfactory-alerts -f        # live logs
sudo systemctl restart forexfactory-alerts  # after editing .env
sudo systemctl stop forexfactory-alerts
```

On macOS, use `launchd` or run it inside `tmux`/`screen` instead.

---

## Configuration reference

| Variable | Default | Description |
| --- | --- | --- |
| `DISCORD_TOKEN` | — | **Required.** Bot token. |
| `GUILD_ID` | empty | Optional test server ID for instant command sync. |
| `ALERT_CHANNEL_ID` | empty | Optional fallback channel; `/setup` is preferred. |
| `DEFAULT_CURRENCIES` | `EUR,USD,GBP,JPY,AUD,CAD,CHF,NZD` | Currencies for new servers. |
| `DEFAULT_MIN_IMPACT` | `high` | `low`, `medium`, `high`, or `all`. |
| `DEFAULT_DIGEST_TIME` | `08:00` | Daily digest time (`HH:MM`) or `off`. |
| `DEFAULT_WEEKLY_DIGEST_TIME` | `off` | Weekly digest time (`HH:MM`) or `off`. |
| `DEFAULT_WEEKLY_DIGEST_DAY` | `sun` | Weekday for the weekly digest (`mon`..`sun` or `0`..`6`). |
| `DEFAULT_REMINDERS` | `15,60` | Minutes before events; comma separated, or `off`. |
| `DEFAULT_TIMEZONE` | `UTC` | IANA timezone used for digest scheduling. |
| `DEFAULT_RELEASE_ALERTS` | `true` | Send an alert at the exact release time. |
| `DEFAULT_RELEASE_SUMMARY` | `true` | Send a post-release actual-vs-forecast summary. |
| `RELEASE_SUMMARY_DELAY_SECONDS` | `30` | Wait after release before fetching the actual value. |
| `RELEASE_SUMMARY_MAX_WAIT_SECONDS` | `900` | Keep retrying for the actual value for this long. |
| `FEED_TTL_SECONDS` | `600` | Calendar feed cache duration. |

Per-server settings are stored in `data/settings.json`; alert state is stored in
`data/state.json`.

---

## Project layout

```text
forexfactory-discord-alerts/
├── bot.py               # Discord commands, alert scheduler, CLI preview
├── calendar_source.py   # ForexFactory feed client, event model, filters
├── html_parser.py       # HTML fallback parser (BeautifulSoup only)
├── config.py            # env defaults + per-guild JSON settings/state
├── formatting.py        # Discord embeds, impact styling, release summaries
├── requirements.txt
├── .env.example
└── run.bat              # Windows launcher (Linux: use systemd, see above)
```

---

## Troubleshooting

- **Slash commands don't appear immediately** — set `GUILD_ID` in `.env` and restart; commands are then synced to that server instantly.
- **No alerts** — run `/test`, check the result of `/settings`, and make sure the bot has View Channel, Send Messages and Embed Links in the target channel.
- **Feed error in logs** — the bot keeps serving the last cached calendar. Check internet access to the ForexFactory calendar endpoints.
- **pip tries to build pandas** — an older revision depended on `forex-pytory`. Pull the latest changes and install `requirements.txt` again; the current version requires no pandas.
- **Times look wrong** — check `timezone` in `/settings`; it only controls when the digest runs and which calendar day a command means. Embed timestamps are always rendered locally by Discord.

---

## Notes and limits

- ForexFactory's weekly feed covers the current week. The HTML fallback fills in dates outside that window (for example next week's events in `/week`), with a six-hour cache per day.
- The weekly JSON feed does not expose released **actual** values. Forecast and previous values are shown in reminders and digests; post-release summaries fetch the actual value from the HTML calendar.
- If ForexFactory has not published an actual value within `RELEASE_SUMMARY_MAX_WAIT_SECONDS`, that summary is skipped rather than sent with an empty result.
- The release summary's better/worse label is a rule-of-thumb comparison of actual vs forecast, not market analysis or a trading signal.
- Respect ForexFactory's terms of use and keep the refresh interval reasonable.

---

## Contributing

Issues and pull requests are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) first and never include tokens, webhook URLs or personal data in issues, logs or commits. See [SECURITY.md](SECURITY.md) for reporting vulnerabilities.

## License

Released under the [MIT License](LICENSE). Not affiliated with ForexFactory, Discord or any broker.
