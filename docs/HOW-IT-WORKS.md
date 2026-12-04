# How Leashbot works

> Leashbot used to be called Dog Bot. It's being turned into an all-round animal-catching bot. Dogs are still the only animal for now, but the code is ready for more (see *Rarity tiers and species* below).

This page explains the code and the hosting setup. It's for anyone (including future you) who wants to understand or change the bot.

## The big picture

```
 Code changes  ──git push──▶  GitHub  ──auto-deploy──▶  Railway  ──online 24/7──▶  Discord
                              stores the code           runs the bot
```

| Piece | What it is | What it does for us |
|---|---|---|
| **Discord Developer Portal** | Where the bot's identity lives | Holds the bot's name, token, invite permissions and intents |
| **GitHub** (`the1er/leashbot`, formerly `the1er/Dogbot`) | Online storage for code, with full history | Every change is a *commit*, so we can see what changed and go back. Railway watches it for updates. |
| **Railway** | A computer in the cloud | Builds the bot from the `Dockerfile`, runs it 24/7, restarts it if it crashes, and redeploys on every push to `main` |
| **Railway Volume** (`/data`) | A disk attached to the Railway server | Keeps `dogbot.db`, so catches survive restarts and updates |
| **Beta** (Railway environment `beta` + the *Leashbot Beta* bot) | A second, separate copy for testing | Runs the `beta` branch in a private test server, with its own token and database. Changes are tested there before they go to `main`. See [HOSTING.md](HOSTING.md#beta-a-separate-test-bot-set-up-2026-12-04). |

The **token is never on GitHub**. It lives in Railway's *Variables* and in your local `.env` file. `.gitignore` keeps it out of the repo.

## Files

| File | Purpose |
|---|---|
| `bot.py` | The whole bot (see below) |
| `cards.py` | Draws the `/profile` card image, and lists the profile **themes** (see *Profiles* below) |
| `assets/fonts/` | The Inter font used on the profile card, with its free license (`OFL.txt`) |
| `requirements.txt` | Python libraries to install: `discord.py`, `python-dotenv`, `pillow` (for drawing images) |
| `Dockerfile` | The recipe Railway uses: Python 3.13, install the libraries, copy `bot.py`, `cards.py` and the fonts, run `bot.py` |
| `.env.example` | A template listing every setting. Copy it to `.env` for local use. |
| `.env` | **Your secrets** (not in Git). Only exists on your PC. |
| `.gitignore` | Keeps `.env`, the database and other junk out of Git |
| `README.md` | Quick start: commands, Discord setup, running it |
| `docs/` | These docs |
| `assets/logo.png` | The bot's pixel-art profile picture |
| `tools/make_logo.py` | Generates the logo from a pixel grid. Edit the grid or colours, then run `py -m pip install pillow` and `py tools/make_logo.py`. |
| `CHANGELOG.md` | What changed, and when |

## Inside `bot.py`

The file is split into sections, top to bottom:

1. **Settings.** These are read from environment variables (`.env` locally, *Variables* on Railway):
   | Variable | Default | Meaning |
   |---|---|---|
   | `DISCORD_TOKEN` | required | The bot's login. Quotes and spaces around it are ignored. |
   | `DEV_GUILD_ID` | empty | If set, slash commands sync instantly to this one server |
   | `MIN_SPAWN_SECONDS` / `MAX_SPAWN_SECONDS` | 120 / 600 | Random wait between spawns |
   | `CATCH_WORD` | `woof` | What players type to catch a **dog** (other species set their own word in `SPECIES_LIST`) |
   | `DB_PATH` | `dogbot.db` (`/data/dogbot.db` in Docker) | Where the database file lives. It's still called `dogbot.db` on purpose: a new file name would mean an empty database. |

2. **Rarity tiers and species.** The bot isn't dog-only anymore. Every animal is a *species*, and they all share the same 9 rarity **tiers**:

   | Tier | Icon | Chance | Catch score | XP | Dog name |
   |---|---|---|---|---|---|
   | Common | ⚪ | 45% | 1 | 10 | 🐕 Mutt |
   | Uncommon | 🟢 | 25% | 2 | 15 | 🐶 Puppy |
   | Rare | 🔵 | 15% | 5 | 25 | 🦮 Good Boy |
   | Super Rare | 💠 | 8% | 10 | 35 | 🐩 Fluffy |
   | Epic | 🟣 | 4% | 25 | 50 | 🐺 Husky |
   | Mythic | 🔮 | 1.8% | 50 | 75 | ✨ Sparkle Shiba |
   | Legendary | 🌟 | 0.8% | 100 | 100 | 👑 Royal Corgi |
   | Rainbow | 🌈 | 0.3% | 250 | 150 | 🌈 Rainbow Doggo |
   | Cosmic | 🌌 | 0.1% | 1000 | 250 | 🌌 Cosmic Hound |

   The chance, catch score, icon and XP live in `TIERS`. Legendary and rarer spawns get a 🚨 alert (`HYPE_TIER`). Each species gives the 9 tiers its own names and emojis, so a Common dog is a "Mutt" and a Common cat could be an "Alley Cat".

   When a spawn happens, the bot first picks a species (all equally likely), then a tier.

   **Adding a new animal** means adding one entry to `SPECIES_LIST` in `bot.py`:
   ```python
   make_species("cat", "Cat", "cats", "🐱", "meow", [
       ("Alley Cat", "🐈"), ("Kitten", "🐱"), ("Tabby", "🐯"), ("Fluffball", "☁️"), ("Black Cat", "🐈‍⬛"),
       ("Sparkle Siamese", "✨"), ("Royal Persian", "👑"), ("Rainbow Kitty", "🌈"), ("Cosmic Cat", "🌌"),
   ]),
   ```
   The parts are: a **key** (`"cat"`, saved in the database, so never change it once people have caught some), the name, the plural, an emoji, the **catch word**, and exactly 9 rarity names from Common to Cosmic. Only dogs have a photo source so far (`random_image`). Other animals spawn without a picture until one is added.

3. **Database** (`Database` class, SQLite). The animal-catching part has three tables:
   - `guild_config` stores which channel each server uses for spawns
   - `catches` stores how many of each species + rarity every player caught, per server
   - Older databases (from before species existed) are upgraded automatically on startup: the bot adds the `species` column and marks every existing catch as a dog. Nobody loses anything.
   - `player_stats` stores each player's fastest catch time
   - The **points system** has four tables of its own (see *The points system* below): `points_config`, `points_balances`, `points_log` and `points_reward_roles`. They're created automatically when the bot starts.
   - `activity` counts messages and voice seconds per person per day (see *Activity* below).
   - **Levels and profiles** have four more: `levels` (each player's total XP per server), `level_config` (per-server level settings), `level_reward_roles` and `profiles` (bio, colour, theme, favorite animal). Also created automatically.

4. **The bot** (`LeashBot` class):
   - **`spawn_loop`** runs every 15 seconds. For each configured channel with no dog waiting, it checks whether that channel's random timer has run out, then calls `spawn_dog`.
   - **`spawn_animal`** picks a species and a rarity, grabs a photo (for dogs: a random one from the free [dog.ceo](https://dog.ceo/dog-api/) API), and posts the "A wild … appeared!" card.
   - **`on_message`** runs for every message. If it's the waiting animal's catch word (`woof` for a dog), the animal is removed from the waiting list immediately, so only the first person wins, and **`handle_catch`** saves it, changes the card to "caught by X in 3.21s" (with score, XP and Dex progress), and schedules the next spawn. Any other message gives chat XP (at most once a minute per person).
   - Every message (from a person, in a server) adds 1 to that person's message count for today.
   - **`on_voice_state_update`** notices people joining and leaving voice; **`voice_loop`** saves voice time every 5 minutes (see *Activity* below).
   - **`grant_xp`** adds XP. When someone levels up, it hands out level roles and posts the level-up message.
   - Spawns waiting to be caught are kept **in memory only**. If the bot restarts, an uncaught animal just disappears.

5. **Slash commands**

   | Command | Who | What |
   |---|---|---|
   | `/setup [channel]` | Manage Server | Start spawning in a channel (the first animal arrives in 10–30s) |
   | `/stop` | Manage Server | Stop spawning in this server |
   | `/forcespawn [species] [tier]` | Manage Server | Spawn an animal right now; both options are optional |
   | `/collection [user]` | Everyone | Your collection per species: every rarity (🔒 if not found yet), Dex progress, score and fastest catch |
   | `/leaderboard [board]` | Everyone | Top 10 by catch score (default), level, points, messages (7 days) or voice time (7 days), plus your own rank |
   | `/dex` | Everyone | Every species and rarity, with chances, score, XP and catch words |
   | `/profile [user]` | Everyone | The big profile card image, see *Profiles* below |
   | `/rank [user]` | Everyone | The small card: level, rank and XP bar |
   | `/serverstats` | Everyone | Server activity: today, 7 and 30 days |
   | `/customize` | Everyone | Change your own profile card |
   | `/help` | Everyone | Every command |
   | `/points ...` | Everyone / admins | The points system, see below |
   | `/levels ...` | Everyone / admins | Level settings and rewards, see *Levels* below |

## The points system

Next to catching animals, members can give each other **points** for anything: helping out, winning a game night, a good meme. These points are **separate** from the points you get for catches (those only count on `/leaderboard`).

**Giving points:** `/points give @user [amount] [reason]`, or react to someone's message with the points emoji (⭐ by default) to give them 1 point. Reactions don't post anything, and reactions that break a rule are silently ignored.

**Rules** (checked in `check_give` in `bot.py`):
- You can't give to yourself or to bots
- **Daily limit:** each person can give 5 points per day in total (the day resets at midnight UTC)
- **Cooldown:** after giving to someone, you wait 1 hour before giving to that same person again
- If a **giver role** is set, only that role and admins can give
- Balances never go below 0

**Settings per server** (`/points config set`, admins only; fill in only what you want to change, and see them with `/points config show`):

| Option | Default | Meaning |
|---|---|---|
| `name` | points | What they're called: karma, coins, rep… |
| `emoji` | ⭐ | Shown next to amounts, and the reaction that gives a point. A custom server emoji works too. |
| `daily_limit` | 5 | Points one person can give per day |
| `cooldown_minutes` | 60 | Wait before giving to the same person again |
| `giver_role` | none | Only this role (and admins) can give. `everyone_can_give: True` removes it again. |
| `reactions` | on | Whether reacting gives points |

**Reward roles:** `/points rewards add @role 100` makes the bot give that role to anyone who reaches 100 points. The bot never takes a reward role away by itself, so a role an admin gave by hand stays. For this to work, the bot needs **Manage Roles**, and its own role must be **above** the reward role in Server Settings → Roles.

**Admin commands:** `/points add` and `/points remove` change anyone's points. They don't count toward limits, and show up in `/points history` marked *(admin)*.

**The tables:**
- `points_config`: one row per server with its settings. Empty columns mean "use the default" (`PointsConfig` in `bot.py`).
- `points_balances`: everyone's current points
- `points_log`: every change (who, to whom, how much, give / react / admin, reason, when). History, daily limits, cooldowns and the 7- and 30-day leaderboards all come from this table.
- `points_reward_roles`: which role is given at how many points

**Why "admins only" is checked in the code:** Discord can only hide a whole command like `/points` from non-admins, not single subcommands. So the admin subcommands check the *Manage Server* permission themselves and reply "Only admins can do that" to everyone else.


## Levels

Everyone has XP **per server**, and XP makes your level.

| How | XP |
|---|---|
| Chatting | 15–25 per message, at most once a minute per person (`CHAT_XP`, `CHAT_XP_COOLDOWN`), so spamming doesn't help |
| Catching an animal | 10 (Common) up to 250 (Cosmic), see the tier table above |
| Receiving points | 10 per point (`XP_PER_POINT`), from `/points give` or a reaction. Points that admins add don't give XP. |

**The level curve** (`xp_to_next` in `bot.py`): going from level *n* to *n+1* takes `5·n² + 50·n + 100` XP. So level 1 takes 100 XP, level 10 takes 1,100 more, and level 30 takes 6,100 more. Early levels come quickly; later ones take a while.

**Level-up messages** show the new level, any theme it unlocks and any new role. With `/levels settings` admins choose where they go (where it happened, a fixed channel, or off) and whether chatting gives XP.

**Level roles:** `/levels rewards add @role 10` gives that role at level 10. As with points reward roles, the bot needs **Manage Roles** and its role must be above the reward role. Roles are never taken away automatically. `/levels set` lets admins set anyone's level (for example to move people over from another level bot).

## Profiles

There are two cards, both drawn by `cards.py` in the person's colour and theme:
- **`/profile` (big):** avatar, level and XP bar, rank, Dex progress, bio, favorite animal, four stats (animals, catch score, points, fastest catch; the points label uses the server's own points name), and an **activity** section: all-time messages, voice time, streak and a chart of messages per day over the last 30 days. Today's bar is a bit brighter.
- **`/rank` (small):** avatar, name, rank, level, XP bar, and messages, streak and animals in one line.

With `/customize`, everyone sets (only fill in what you want to change):
- **bio**: up to 150 characters; `-` removes it
- **color**: one of 10 named colours, or any hex code like `#FF9F43`. Used for the avatar ring, level badge, XP bar and your embeds.
- **theme**: the card background
- **favorite**: an animal you've caught (the list only shows yours)

You see a private preview of your card after every change.

**Themes** (in `THEMES` in `cards.py`):

| Theme | Unlocks at |
|---|---|
| Midnight (with paw prints, the default), Forest | right away |
| Ocean | level 5 |
| Sunset | level 10 |
| Candy | level 15 |
| Ember | level 20 |
| Aurora (with stars) | level 30 |
| Cosmic (with stars) | level 50 |

Adding a theme means adding a line to `THEMES`: a key (saved in the database, never change it), a name, the unlock level, two gradient colours and an optional pattern (`paws`, `dots` or `stars`).

The card font has no emoji or Chinese/Japanese/Korean characters, so those are left out of names and bios on the card. If a name has nothing else, the card shows the username.

## Activity

The bot keeps count of how active everyone is, per server, in the `activity` table: one row per person per day, with the number of **messages** and the **seconds in voice**.

- **Only counts are stored**, never what anyone writes or says.
- **Days are in UTC.** That's 1:00 in the Netherlands in winter (2:00 in summer). Messages just after midnight Dutch time count for the day before.
- **Messages:** every message in the server counts, including catch words. (Chat XP is separate: that's at most once a minute.)
- **Voice:** the bot notes when someone joins a voice channel and adds the time when they leave. The AFK channel doesn't count. While someone is in voice, the time is saved every 5 minutes (`voice_loop`), so a restart or redeploy loses at most 5 minutes. When the bot starts, it also picks up people who are already in voice.
- **Streak:** days in a row with at least one message or some voice time. Today still counts as "not over yet": if you were active yesterday but not yet today, your streak stays.
- Tracking started on 4 December 2026 on beta (and on the day this reaches production there). Activity from before then isn't known.

Where it shows up: the big `/profile` card, the small `/rank` card, the messages and voice boards in `/leaderboard`, and `/serverstats`.

## Discord settings the bot needs
- **Installation:** Guild Install only
- **Scopes:** `bot` and `applications.commands`
- **Permissions** (`268520448`): View Channels, Send Messages, Embed Links, Read Message History, Manage Roles. Before the points system it was `84992` (without Manage Roles), which still works for everything except reward roles.
- **Role order:** for points and level reward roles, the bot's role must be above them in Server Settings → Roles
- **Privileged intents:** **Message Content Intent ON**. Without it, the bot can't read catch words like `woof` and crashes at startup.
