# How Leashbot works

> Leashbot used to be called Dog Bot. It's now an animal-catching bot with 22 dogs and cats (see *Tiers and animals* below).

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
| `cards.py` | Draws all the images: the profile and rank cards, the sprite on spawns, `/collection`, `/dex`, and the points card, podium, give card and history timeline. Also lists the profile **themes** (see *Profiles* below) |
| `assets/fonts/` | The Inter font used on the images, with its free license (`OFL.txt`) |
| `assets/sprites/` | One 24×24 pixel-art PNG per animal. The bot enlarges them without blurring. |
| `requirements.txt` | Python libraries to install: `discord.py`, `python-dotenv`, `pillow` (for drawing images) |
| `Dockerfile` | The recipe Railway uses: Python 3.13, install the libraries, copy `bot.py`, `cards.py`, the fonts and the sprites, run `bot.py` |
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
   | `CATCH_WORD` | `woof` | What players type to catch a **dog** |
   | `CAT_CATCH_WORD` | `meow` | What players type to catch a **cat** |
   | `OWNER_IDS` | empty | Extra bot owners (user IDs, comma-separated) for `/owner`. The app's owner always counts. |
   | `DB_PATH` | `dogbot.db` (`/data/dogbot.db` in Docker) | Where the database file lives. It's still called `dogbot.db` on purpose: a new file name would mean an empty database. |

2. **Tiers and animals.** There are **22 animals** (dogs and cats) in **7 rarity tiers**. Each animal has its own 24×24 pixel-art sprite in `assets/sprites/`.

   | Tier | Icon | Chance | Catch score | XP | Dogs | Cats |
   |---|---|---|---|---|---|---|
   | Common | ⚪ | 50% | 1 | 10 | Labrador, Beagle, Pug | Tabby, Black Cat, Ginger Cat |
   | Uncommon | 🟢 | 25% | 3 | 20 | Husky, Corgi | Siamese, Persian |
   | Rare | 🔵 | 13% | 10 | 35 | Samoyed, Shiba Inu | Maine Coon, Sphynx |
   | Epic | 🟣 | 7% | 25 | 60 | Tibetan Mastiff | Snow Leopard |
   | Legendary | 🟡 | 4% | 75 | 100 | Grey Wolf | Lion |
   | Mythic | 🔴 | 0.9% | 250 | 175 | Cerberus Pup | Nine-Tailed Cat |
   | Secret | 🌈 | 0.1% | 1000 | 300 | Russel (the dev dog) | Cosmic Cat |

   A spawn first picks a **tier** (by the chances above), then a random animal from that tier. The chance in the spawn message is the tier's chance.

   The tier settings live in `TIERS`; Legendary and rarer get a 🚨 alert (`HYPE_TIER`) and a glowing card, and Secret cards get a rainbow border. Secret animals stay `???` in `/dex` until someone in the server has caught one.

   To catch, type the animal's **catch word**: `woof` for dogs, `meow` for cats (change them with the `CATCH_WORD` and `CAT_CATCH_WORD` variables).

   **Adding an animal:**
   1. Draw a 24×24 PNG with a transparent background and save it as `assets/sprites/<name>.png` (lowercase, spaces become `_`, e.g. `golden_retriever.png`).
   2. Add one line to `ANIMALS_RAW` in `bot.py`: species, name, emoji, tier, and optionally a label for the card (Russel says "DEV DOG" instead of "DOG"):
      ```python
      ("dog", "Golden Retriever", "🦮", "Rare"),
      ```
   The name is saved in the database, so don't rename an animal once people have caught it. A new **species** (like birds) also needs an entry in `SPECIES_INFO` with its own catch word.

   **Old dog names.** Before the sprites, there was one dog per tier with made-up names. When the bot starts, it renames those catches to the new animals, adding the counts together if someone already has the new one (`LEGACY_DOGS` in `bot.py`): Mutt → Pug, Puppy → Beagle, Good Boy → Labrador, Fluffy → Samoyed, Husky stays Husky, Sparkle Shiba → Shiba Inu, Royal Corgi → Corgi, Rainbow Doggo → Grey Wolf, Cosmic Hound → Cerberus Pup. Favorites on profiles are renamed too. Catch scores are calculated from the new tiers, so they change a bit.

3. **Database** (`Database` class, SQLite). The animal-catching part has three tables:
   - `guild_config` stores which channel each server uses for spawns
   - `catches` stores how many of each species + rarity every player caught, per server
   - Older databases (from before species existed) are upgraded automatically on startup: the bot adds the `species` column and marks every existing catch as a dog. Nobody loses anything.
   - `player_stats` stores each player's fastest catch time
   - The **points system** has its own tables (see *The points system* below): `points_config`, `points_balances`, `points_log`, `points_reward_roles`, `shop_items`, `shop_purchases` and `points_seasons`. They're created automatically when the bot starts.
   - `activity` counts messages and voice seconds per person per day (see *Activity* below).
   - **Levels and profiles** have four more: `levels` (each player's total XP per server), `level_config` (per-server level settings), `level_reward_roles` and `profiles` (bio, colour, theme, favorite animal). Also created automatically.

4. **The bot** (`LeashBot` class):
   - **`spawn_loop`** runs every 15 seconds. For each configured channel with no dog waiting, it checks whether that channel's random timer has run out, then calls `spawn_animal`.
   - **`spawn_animal`** picks an animal and posts "A wild … appeared!" as a compact message in the tier's colour, with the animal's sprite as a small picture in the corner. The sprites are enlarged once and then kept in memory.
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
   | `/forcespawn [animal] [tier]` | Manage Server | Spawn an animal right now; pick an animal, a tier (random animal from it) or neither |
   | `/collection [user]` | Everyone | An image of every animal: the ones you have in colour with ×count, the rest as dark silhouettes |
   | `/leaderboard [board]` | Everyone | Top 10 by catch score (default), level, points, messages (7 days) or voice time (7 days), plus your own rank |
   | `/dex` | Everyone | An image of all 22 animals by tier, with each tier's chance (Secret ones stay ??? until someone here catches one) |
   | `/profile [user]` | Everyone | The **profile hub**: the big card with buttons for the rank card, collection and Customize, see *Profiles* below |
   | `/rank [user]` | Everyone | The small card: level, rank and XP bar |
   | `/serverstats` | Everyone | Server activity: today, 7 and 30 days |
   | `/customize` | Everyone | Opens the customize menus directly |
   | `/help` | Everyone | Every command |
   | `/points ...` | Everyone / managers / admins | The points system, see below |
   | `/shop` | Everyone | Spend points |
   | `/shop-manage ...` | Managers / admins | Fill the shop |
   | `/owner ...` | Bot owner | Status and tools, see below |
   | `/levels ...` | Everyone / admins | Level settings and rewards, see *Levels* below |

## The points system

Next to catching animals, members can give each other **points** for anything: helping out, winning a game night, a good meme. These points are **separate** from the catch score (which only counts on `/leaderboard`). Each server picks its own name and emoji, like ⭐ karma or 🪙 coins.

**Giving points:** `/points give @user [amount] [reason]`, or react to someone's message with the points emoji (⭐ by default) to give them 1 point. `/points give` posts a small picture (giver → +amount → receiver) with the reason underneath; gifts of 5 or more, and gifts during a bonus event, get a gold frame. Reactions don't post anything, and reactions that break a rule are silently ignored.

**Rules** (checked in `check_give` in `bot.py`):
- You can't give to yourself or to bots
- **Daily limit:** each person can give 5 points per day in total (the day resets at midnight UTC)
- **Cooldown:** after giving to someone, you wait 1 hour before giving to that same person again
- If a **giver role** is set, only that role and admins can give
- Balances never go below 0

### The pictures
All drawn by `cards.py`, in the same style as the profile cards:

| Command | Shows |
|---|---|
| `/points balance [user]` | The **points card**: balance, rank, season badges, progress to the next reward role, received and given in the last 7 days, all-time total, and a 30-day chart. It uses the person's profile colour and theme. |
| `/points leaderboard [period]` | A **podium** with the top 3 (gold, silver, bronze, a crown for #1), places 4–10 underneath, and your own place at the bottom if you're not in the top 10. Also on `/leaderboard` → Points. |
| `/points history [user]` | A **timeline** of the last 10 changes, colour-coded: green received, red given, blue added/removed by an admin, orange bonus, purple bought in the shop. |

### Who can do what

| Who | Can |
|---|---|
| Everyone | Give, see cards, leaderboards and history, use `/shop`, `/points season info`, `/points rewards list` |
| **Points Managers** (a role an admin picks with `/points config set manager_role:`) | `/points add`, `/points remove`, `/shop-manage`, `/points bonus start/stop`, `/points season end`, `/points recap` |
| **Admins** (Manage Server) | Everything Points Managers can, plus `/points config set` and `/points rewards add/remove` |
| **The bot owner** | Everything, in every server, plus `/owner` (see below) |

Discord can only hide a whole command like `/points` from non-admins, not single subcommands. So these subcommands check the permissions themselves and reply "Only admins … can do that" to everyone else (`require_admin`, `require_manager`, `require_owner` in `bot.py`).

**The log channel:** with `/points config set log_channel: #channel`, every admin action is posted there: points added or removed (with the reason), setting changes, reward roles, shop items added or removed, purchases, bonus events, seasons and owner resets. Good for keeping track of who did what.

### Settings per server
`/points config set`, admins only. Fill in only what you want to change, and see everything with `/points config show`.

| Option | Default | Meaning |
|---|---|---|
| `name` | points | What they're called: karma, coins, rep… |
| `emoji` | ⭐ | Shown next to amounts, and the reaction that gives a point. A custom server emoji works too. |
| `daily_limit` | 5 | Points one person can give per day |
| `cooldown_minutes` | 60 | Wait before giving to the same person again |
| `giver_role` | none | Only this role (and admins) can give. `everyone_can_give: True` removes it again. |
| `reactions` | on | Whether reacting gives points |
| `manager_role` | none | The Points Manager role |
| `log_channel` | none | Where admin actions are posted |
| `recap_channel` | none | Where the weekly recap and season results are posted |
| `monthly_seasons` | off | End the season automatically on the 1st of every month |
| `turn_off` | | Removes the manager role, log channel, recap channel or giver role |

**Reward roles:** `/points rewards add @role 100` makes the bot give that role to anyone who reaches 100 points. The bot never takes a reward role away by itself, so a role an admin gave by hand stays. For this to work, the bot needs **Manage Roles**, and its own role must be **above** the reward role in Server Settings → Roles. `/points rewards list` shows ✅ for the ones you've reached.

### The shop
Members spend points with **`/shop`**. It opens a private menu: pick an item, see the price and your balance, then press **Buy**. The purchase is announced in the channel and posted in the log channel.

Admins and Points Managers fill the shop:
- `/shop-manage add name price [description] [emoji] [role] [stock]`
  - With a **role**, buying gives that role automatically (the bot needs Manage Roles, like reward roles). You can't buy a role you already have.
  - Without a role, it's a "custom" item, like *Pick the next movie night*. Staff hand it out themselves; `/shop-manage purchases` lists the last 15 purchases.
  - **stock** limits how many can be bought (empty = unlimited). Sold-out items stay visible.
- `/shop-manage remove item` takes an item out (old purchases are kept)

Spending lowers your balance, so it also lowers your place on the season leaderboard. The all-time total on your points card doesn't change.

### Bonus events
`/points bonus start multiplier:2x hours:24` makes every point given count 2 (or 3) times, until the time runs out or someone runs `/points bonus stop`. The bot announces it, the points card shows a *2x BONUS* label, and give messages show 🔥. The extra points are saved as a separate *bonus* entry, so they don't use up the giver's daily limit.

### Seasons
A season is a round of the points game. `/points season end` (with a confirm button):
1. saves the **top 3** of the season,
2. sets **everyone's balance back to 0**,
3. starts the next season, and posts the winners on a podium (in the channel, and the recap channel if set).

Winners get a **badge** on their points card, like *S1 1ST*. All-time totals, history and reward roles stay. `/points season info` shows the current season and past winners. With `monthly_seasons: True`, the bot ends the season by itself on the 1st of every month (UTC).

### Weekly recap
With a `recap_channel`, the bot posts a recap every **Monday** (UTC): the week's top receivers on a podium, how many points were given and by how many people, the most generous givers, and a highlight (the biggest gift with a reason). `/points recap` posts one right away, which is handy for testing.

A background job (`points_loop` in `bot.py`, every 10 minutes) posts the recap, ends bonus events and ends monthly seasons.

### Bot owner commands
The **bot owner** is whoever owns the bot application in the Discord Developer Portal (or its team members), plus anyone listed in the `OWNER_IDS` variable. `/owner` is hidden from non-admins, and only the owner can use it:

| Command | What it does |
|---|---|
| `/owner stats` | Servers, members, uptime, ping, database size, version (the GitHub commit Railway deployed) and all-time totals |
| `/owner servers` | Every server the bot is in |
| `/owner reset @user what` | Wipes someone's points, levels, catches or everything **in this server** (with a confirm button) |
| `/owner sync` | Sends the slash commands to Discord again |

### The tables
- `points_config`: one row per server with its settings. Empty columns mean "use the default" (`PointsConfig` in `bot.py`). Older databases get the new columns added automatically on startup (`_add_columns`).
- `points_balances`: everyone's current points (this season)
- `points_log`: every change (who, to whom, how much, the kind, reason, when). Kinds: `give`, `react`, `admin`, `bonus` and `shop`. History, daily limits, cooldowns, the 7- and 30-day leaderboards, the recap and all-time totals come from this table.
- `points_reward_roles`: which role is given at how many points
- `shop_items` and `shop_purchases`: the shop and what people bought
- `points_seasons`: the top 3 of every finished season (the badges)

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

**The hub.** `/profile` posts the big card with buttons underneath:

| Button | Shows |
|---|---|
| 🪪 Profile | The big card |
| 🏷️ Rank card | The small card |
| 🐾 Collection | The collection image |
| 🎨 Customize | Opens the customize menus (only on your own profile) |

Pressing a button swaps the picture in the same message. Only the person who ran `/profile` can press the buttons; anyone else gets a private "open your own with /profile". After 10 minutes without use the buttons disappear (run `/profile` again). Code: `HubView` in `bot.py`.

**Customizing.** The 🎨 button (or `/customize`) opens a private panel with a preview of your card and drop-down menus:
- **Background theme**: all 8 themes; locked ones show 🔒 and the level they unlock at
- **Accent colour**: 10 named colours, or *Custom colour…*, which opens a small form for a hex code like `#FF9F43`. Used for the avatar ring, level badge, XP bar and your embeds.
- **Favorite animal**: up to 24 of your caught animals, rarest first, or *No favorite*. Its sprite shows on your card.
- **✏️ Edit bio** opens a form (up to 150 characters; leave it empty to remove the bio)
- **✅ Done** closes the panel

Every choice is saved immediately: the preview updates, and so does the hub message if you opened it from there. Code: `CustomizeView`, `BioModal` and `HexModal` in `bot.py`.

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
