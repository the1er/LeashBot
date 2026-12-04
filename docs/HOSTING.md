# Hosting & development

## Running on Railway (production)
The bot is deployed from GitHub repo `the1er/leashbot` (formerly `the1er/Dogbot`), branch `main`.

**Setup** (already done once):
1. Railway → New Project → Deploy from GitHub repo → `leashbot`. Railway finds the `Dockerfile` by itself.
2. **Variables:** `DISCORD_TOKEN` = the token only (no `DISCORD_TOKEN=` prefix, no quotes).
3. **Volume:** mount path `/data`. This is where `dogbot.db` lives.

**Updating:** push to `main`, and Railway rebuilds and restarts within about a minute. Nothing else is needed.

**Checking on it:** Railway → your bot's service → Deployments → *View logs*. A healthy start ends with `Logged in as …`.

## Running on your PC (testing)
Windows, Python 3.13+ (start it with `py`):
```
py -m pip install -r requirements.txt
py bot.py
```
Needs a `.env` file with `DISCORD_TOKEN=...`. Stop it with Ctrl+C.

⚠️ **Never run the PC copy and the Railway copy with the same token at the same time.** Every animal would spawn and be caught twice. For local testing, ideally create a second "test bot" application in the Developer Portal with its own token and a private test server.

## Troubleshooting

| Symptom / log message | Cause | Fix |
|---|---|---|
| `Python was not found` (Windows) | The Microsoft Store placeholder is used instead of real Python | Use `py` instead of `python`, or turn off the aliases in Settings → Apps → Advanced app settings → App execution aliases |
| `No module named 'audioop'` | discord.py is too old for the Python version | Use `discord.py>=2.5` (we pin 2.7.1) |
| `PrivilegedIntentsRequired` | Message Content Intent is off | Developer Portal → Bot → turn on Message Content Intent → Save |
| `Improper token has been passed` / `401 Unauthorized` | The token is wrong or was reset | Reset Token, then paste the new one in Railway Variables **and** your local `.env` |
| `DISCORD_TOKEN is missing` | The variable isn't set | Add `DISCORD_TOKEN` in Railway Variables / `.env` |
| Railway: *"The Dockerfile failed validation"* | Railway doesn't allow `VOLUME` in a Dockerfile | Don't use `VOLUME`; use a Railway Volume at `/data` |
| Slash commands don't show up | Global commands take time to appear the first time | Wait a few minutes / press Ctrl+R in Discord, or set `DEV_GUILD_ID` |
| Collections reset after an update | No Railway Volume is attached | Add a Volume at `/data` |
| Railway stops deploying after the GitHub repo was renamed | Railway lost track of the repo | Railway → service → Settings → Source: reconnect it to `the1er/leashbot` |
| `/kennel` or `/dogdex` still show up, or say *"Unknown command"* | Discord remembers the old command names for a while | Use `/collection` and `/dex`. Press Ctrl+R in Discord; the old ones disappear by themselves. |
| `/points rewards add` says *"I can't hand out …"*, or the log says `Missing Manage Roles` | The bot may not give that role | Server Settings → Roles: give the bot's role **Manage Roles** and drag it **above** the reward roles. (Or re-invite it with permissions `268520448`.) |
| Reacting with ⭐ doesn't give a point | Reactions are off, a different emoji is set, or a rule blocks it (own message, daily limit, cooldown) | Check `/points config show`. Rule-breaking reactions are ignored without a message; `/points give` tells you why. |
| `/points` doesn't show up, or shows old options | Discord hasn't refreshed the commands yet | Press Ctrl+R in Discord, wait a few minutes, or set `DEV_GUILD_ID` |
| `PyNaCl is not installed` / `davey is not installed` warnings | Voice libraries aren't installed | Harmless. Ignore them, since the bot doesn't use voice. |
