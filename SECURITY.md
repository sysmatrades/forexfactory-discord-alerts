# Security Policy

## Reporting a vulnerability

Please **do not** open a public issue for security problems, leaked secrets, or
personal data. Report them privately through GitHub Security Advisories on this
repository (**Security → Report a vulnerability**) or contact
[@sysmatrades](https://github.com/sysmatrades).

Include the affected behavior, reproduction steps, and potential impact. Please
allow time for a fix before public disclosure.

## Deployment notes

This bot only needs outbound access to Discord and the ForexFactory calendar
endpoints.

- Protect `.env` and `DISCORD_TOKEN`. They are git-ignored and must never be
  committed or pasted into issues, screenshots or logs.
- The bot requires only the `bot` and `applications.commands` scopes and the
  `View Channels`, `Send Messages`, `Embed Links` permissions. Do not enable
  privileged intents unless you deliberately add features that need them.
- Rotate the bot token in the Discord Developer Portal if it is ever exposed.
- Restrict who can run `/setup` in your server; it is limited to members with
  **Manage Server**.
- Use synthetic values such as `123456789012345678` and `example.com` in
  examples and tests. Never include real guild/channel IDs or tokens.
