# Hosting & development

## Running on Railway (production)
The bot is deployed from GitHub repo `the1er/leashbot` (formerly `the1er/Dogbot`), branch `main`.

**Setup** (already done once):
1. Railway → New Project → Deploy from GitHub repo → `leashbot`. Railway finds the `Dockerfile` by itself.
2. **Variables:** `DISCORD_TOKEN` = the token only (no `DISCORD_TOKEN=` prefix, no quotes).
3. **Volume:** mount path `/data`. This is where `dogbot.db` lives.

**Updating:** push to `main`, and Railway rebuilds and restarts within about a minute. Nothing else is needed.

**Checking on it:** Railway → your bot's service → Deployments → *View logs*. A healthy start ends with `Logged in as …`.

## Beta: a separate test bot (set up 2026-12-04)
Changes are tried out on a **second bot** first, so the real bot and everyone's real catches and points are never at risk.

```
beta branch ──▶ Railway "beta" environment ──▶ Leashbot Beta ──▶ private test server
main branch ──▶ Railway "production"       ──▶ Leashbot      ──▶ the real servers
```

**The workflow:**
1. New changes go to the `beta` branch on GitHub. Railway's beta environment deploys them to Leashbot Beta.
2. Try them out in the private test server.
3. When everything works, merge `beta` into `main` (on GitHub: a pull request from `beta` to `main` → Merge). Production updates within about a minute.

**1. The beta bot in the Discord Developer Portal** (a separate application, "Leashbot Beta"):
- **Bot** tab: Reset Token and copy it (this is the beta token, never mix it up with the real one). Turn on **Message Content Intent** → Save.
- **Installation** tab: Guild Install only.
- **OAuth2 → URL Generator:**
  - Scopes: tick only **`bot`** and **`applications.commands`**. Leave the rest, and *Redirects* above it, alone: those are for websites that log people in, not for bots.
  - Bot Permissions (appears after ticking `bot`): **View Channels**, **Send Messages**, **Embed Links**, **Read Message History**, **Manage Roles**. Together that's permissions number `268520448`, the same as the real bot.
  - Open the Generated URL and invite the bot **only to the private test server**.
- In the test server: Server Settings → Roles, drag the beta bot's role above any role you want to use as a points reward.

**2. The beta environment in Railway:**
1. In the project, open the environment menu at the top → **New Environment** → name it `beta`. An empty environment is what we used: it starts with no service, which is safer than duplicating production (a copy would also copy the real bot's token).
2. In the beta environment: **+ Create → GitHub Repo → `the1er/LeashBot`**. A first deploy may fail because the token is missing; that's fine. Then open the new service → Settings → **Source**: set the branch to `beta`.
3. **Variables:** a new service starts with none, and every environment has its own (production's don't show up in beta). Click the service → **Variables** tab (not the project's *Shared Variables*) → **+ New Variable**, or **Raw Editor** to paste several at once:
   - `DISCORD_TOKEN` = the **beta** bot's token (no quotes, no `DISCORD_TOKEN=` in front)
   - `DEV_GUILD_ID` = the test server's ID (commands then appear instantly). Copy it with Developer Mode on: right-click the server → Copy Server ID.
   - Optional, for faster testing: `MIN_SPAWN_SECONDS=30` and `MAX_SPAWN_SECONDS=90`
   - `DB_PATH` is **not** needed: the Dockerfile already sets it to `/data/dogbot.db`
4. Add a **Volume** to the beta service (+ Create → Volume, or right-click the service) with mount path `/data`. It's the beta bot's own, so test data never mixes with the real data.
5. Click the purple **Deploy / Apply changes** bar at the top (Railway doesn't apply setting changes until you do). Then check the logs for `Logged in as Leashbot Beta…`.

**Cost:** the beta bot uses about as much as the real one. Keep an eye on Railway's usage page. To save money, you can remove the beta service's deployment when you're not testing, and redeploy when you are.

⚠️ **Never put the real bot's token in the beta environment** (or the other way round). Two copies with the same token make every animal spawn and get caught twice.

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
| `PrivilegedIntentsRequired` (the log repeats *"session has been invalidated"* and the bot keeps restarting) | Message Content Intent is off **for this bot**. Every bot application has its own switch: turning it on for Leashbot doesn't count for Leashbot Beta. | Developer Portal → pick the right bot (check the name top left) → Bot → turn on Message Content Intent → **Save Changes**. Railway keeps restarting the bot, so it comes online by itself, no redeploy needed. |
| `Improper token has been passed` / `401 Unauthorized` | The token is wrong or was reset | Reset Token, then paste the new one in Railway Variables **and** your local `.env` |
| `DISCORD_TOKEN is missing` | The variable isn't set | Add `DISCORD_TOKEN` in Railway Variables / `.env` |
| Railway: *"The Dockerfile failed validation"* | Railway doesn't allow `VOLUME` in a Dockerfile | Don't use `VOLUME`; use a Railway Volume at `/data` |
| Beta log says `Synced global commands` instead of `Synced commands to dev guild` | `DEV_GUILD_ID` isn't set in the beta environment | Add `DEV_GUILD_ID` (the test server's ID) to the beta service's Variables and apply |
| Slash commands don't show up | Global commands take time to appear the first time | Wait a few minutes / press Ctrl+R in Discord, or set `DEV_GUILD_ID` |
| Collections reset after an update | No Railway Volume is attached | Add a Volume at `/data` |
| Railway stops deploying after the GitHub repo was renamed | Railway lost track of the repo | Railway → service → Settings → Source: reconnect it to `the1er/leashbot` |
| `/kennel` or `/dogdex` still show up, or say *"Unknown command"* | Discord remembers the old command names for a while | Use `/collection` and `/dex`. Press Ctrl+R in Discord; the old ones disappear by themselves. |
| `/points rewards add` says *"I can't hand out …"*, or the log says `Missing Manage Roles` | The bot may not give that role | Server Settings → Roles: give the bot's role **Manage Roles** and drag it **above** the reward roles. (Or re-invite it with permissions `268520448`.) |
| Reacting with ⭐ doesn't give a point | Reactions are off, a different emoji is set, or a rule blocks it (own message, daily limit, cooldown) | Check `/points config show`. Rule-breaking reactions are ignored without a message; `/points give` tells you why. |
| `/points` doesn't show up, or shows old options | Discord hasn't refreshed the commands yet | Press Ctrl+R in Discord, wait a few minutes, or set `DEV_GUILD_ID` |
| Everything happens twice (two spawns, double replies) | Two copies are running with the **same token** (beta and production, or your PC and Railway) | Each copy needs its own bot: beta uses the Leashbot Beta token only. Check `DISCORD_TOKEN` in each Railway environment. |
| The beta bot runs old code, or the real bot got a beta change | An environment follows the wrong branch | Railway → that environment → service → Settings → Source: beta follows `beta`, production follows `main` |
| Test catches show up in the real server, or the beta bot sees real data | Both environments share one Volume | Give the beta service its own Volume at `/data` |
| A new Railway environment won't deploy / has nothing in it | It was created empty, so it has no service yet | In that environment: + Create → GitHub Repo → `the1er/LeashBot`, then set branch, variables and Volume |
| The beta service has no Variables | Variables belong to one environment and a new service starts empty | Add them in the beta service's Variables tab (see the Beta section) |
| Railway changes don't seem to do anything | Changes are waiting to be applied | Click the purple **Deploy / Apply changes** bar at the top |
| *"Integration requires code grant"* when inviting the bot | "Requires OAuth2 Code Grant" is turned on | Developer Portal → Bot tab: turn it off |
| `/profile` says *"Something went wrong drawing that profile card"*, and the log mentions `cannot open resource` or `Inter-` | The font files are missing from the image | Check that `assets/fonts/` is in GitHub and the Dockerfile has `COPY assets/fonts ./assets/fonts` |
| `No module named 'PIL'` | Pillow isn't installed | It's in `requirements.txt`. Locally run `py -m pip install -r requirements.txt` again. |
| Spawns, `/collection` or `/dex` say *"Something went wrong"*, and the log mentions `assets/sprites` or `No such file` | The sprite images are missing from the image Railway built | Check that `assets/sprites/` is in GitHub and the Dockerfile has `COPY assets/sprites ./assets/sprites` |
| An animal shows up as an empty square | Its PNG is missing or named differently | The file must be `assets/sprites/<name>.png`, lowercase with `_` for spaces (e.g. `tibetan_mastiff.png`) |
| Old catches like *Mutt* or *Cosmic Hound* are gone | They were renamed to the new animals on startup | Normal: see *Old dog names* in HOW-IT-WORKS.md. The counts were kept. |
| The buttons under `/profile` stopped working or disappeared | They stop after 10 minutes, or the bot restarted | Run `/profile` again |
| *"This isn't your menu"* when pressing a `/profile` button | Only the person who ran the command can use its buttons | Run your own `/profile` |
| *"This interaction failed"* on a menu or button | The bot was restarting, or took too long | Try again; if it keeps happening, check the Railway log for an error |
| `/owner` says *"Only the bot's owner can use this"* | You're not the owner of the bot application in the Developer Portal | Add your Discord user ID to the `OWNER_IDS` variable in Railway (Discord: Settings → Advanced → Developer Mode, then right-click yourself → Copy User ID) |
| `/owner` doesn't show up at all | It's hidden from people without Administrator in that server | Use it in a server where you're an admin |
| The weekly recap never comes | No recap channel set, it isn't Monday (UTC) yet, or the bot can't post there | `/points config set recap_channel: #channel`, and check the bot may **Send Messages**, **Embed Links** and **Attach Files** there. `/points recap` posts one right away to test. |
| Nothing appears in the log channel | No log channel set, or the bot can't post there | `/points config set log_channel: #channel`, and check the channel permissions |
| Buying a role in `/shop` says *"I can't give that role right now"* | The bot lost Manage Roles, or the role is above the bot's role | Server Settings → Roles: drag the bot's role above it. Nobody loses points: nothing is bought. |
| `/shop-manage add` says something *"isn't an emoji"* | The emoji option only takes a real emoji | Use one like 💎, or a server emoji, or leave it empty |
| The bonus event is still shown after it ended | The bot checks every 10 minutes | Wait a few minutes, or use `/points bonus stop` |
| Points pictures say *"The application did not respond"* | Drawing took too long, often right after a restart | Try again; if it keeps happening, check the Railway log |
| `/customize` says a theme is 🔒 locked | Themes unlock at a level | See `/levels rewards list`. Admins can use `/levels set` for testing. |
| Voice time stays at 0 | The bot can't see the voice channel, or people are in the AFK channel (which doesn't count) | Give the bot **View Channel** on the voice channels |
| The 30-day chart or streak seems a day off | Days are counted in UTC | Normal: midnight UTC is 1:00 (winter) or 2:00 (summer) in the Netherlands |
| Nobody gets XP from chatting | Chat XP is turned off, or the bot can't read messages | `/levels settings` → `chat_xp: True`. Also check Message Content Intent. |
| `PyNaCl is not installed` / `davey is not installed` warnings | Voice libraries aren't installed | Harmless. Ignore them, since the bot doesn't use voice. |
