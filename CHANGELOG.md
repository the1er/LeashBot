# Changelog

## 2026-12-07: points system taken out for now (on `beta`)
- The whole points system is switched off: `/points`, `/shop`, `/shop-manage` and giving points by reacting with ⭐ are gone. It had become too big; it may come back later in a simpler form.
- The code is saved on the GitHub branch **`backup/points`**, and all points data stays in the database (the bot just doesn't use it), so nothing is lost
- The profile card shows **Total XP** where the points used to be
- `/leaderboard` no longer has a points board; XP now only comes from chatting and catching
- `/owner` stays (stats, servers, reset, sync); `/owner reset` no longer has a points option

## 2026-12-04: points get a makeover, shop, seasons and permissions (on `beta`)
**New look**
- `/points balance` is a **points card** picture: balance, rank, season badges, next reward role, received/given this week, all-time total and a 30-day chart
- `/points leaderboard` (and `/leaderboard` → Points) is a **podium** picture with avatars: top 3 on gold/silver/bronze, a crown for #1, places 4–10 below and your own place at the bottom
- `/points give` shows a small picture: giver → +amount → receiver. Big gifts (5+) and bonus gifts get a gold frame.
- `/points history` is a colour-coded **timeline** with avatars
- `/points rewards list` shows ✅ for rewards you've reached

**Shop, seasons, events**
- **`/shop`**: spend points on roles (given automatically) or custom rewards. Admins and Points Managers fill it with `/shop-manage add/remove/purchases`, with optional stock limits.
- **Seasons**: `/points season end` saves the top 3, gives them a badge (like *S1 1ST*) and resets balances to 0. All-time totals stay. Optionally automatic every month. `/points season info` shows past winners.
- **Bonus events**: `/points bonus start` makes points count 2x or 3x for a few hours
- **Weekly recap** every Monday in a channel of your choice: top receivers, most generous givers and a highlight. `/points recap` posts one now.

**Permissions**
- **Points Manager role**: lets moderators add/remove points and run the shop, bonus events and seasons, without Manage Server
- **Log channel**: every admin action and purchase is posted there
- **Bot owner**: `/owner stats`, `/owner servers`, `/owner reset` and `/owner sync`, only for the owner of the bot (or the IDs in the new `OWNER_IDS` variable). The owner also passes every admin check.

**Technical**
- New tables `shop_items`, `shop_purchases` and `points_seasons`; new columns in `points_config` are added to older databases automatically
- New background job `points_loop` (every 10 minutes) for recaps, bonus events and monthly seasons

## 2026-12-04: pixel-art animals, profile hub and customize menus (on `beta`)
**Animals**
- **22 pixel-art animals** replace the old one-dog-per-tier system: 12 dogs and 10 cats. Dogs are caught with `woof`, cats with `meow`.
- **7 tiers** instead of 9: Common 50%, Uncommon 25%, Rare 13%, Epic 7%, Legendary 4%, Mythic 0.9%, Secret 0.1%
- Spawns are a compact message in the tier's colour with the animal's **sprite** in the corner. The random dog photos are gone.
- `/collection` and `/dex` are now **images**: a grid of cards per tier. Animals you don't have are silhouettes; Secret animals stay `???` in the Dex until someone in the server catches one.
- `/forcespawn` lets admins pick a specific animal or a tier
- Old catches are **renamed automatically** to the new animals (Mutt → Pug, Cosmic Hound → Cerberus Pup, etc.), keeping the counts. Catch scores are recalculated with the new tiers.

**Profile hub**
- `/profile` is now a **hub**: the big card with buttons to switch to the rank card, your collection, or Customize. Only the person who opened it can press the buttons.
- **Customize with menus** instead of typing: drop-downs for theme (locked ones show 🔒), colour (or a custom hex code in a small form) and favorite animal; a form for the bio. The preview updates straight away.
- Your favorite animal's sprite shows on your profile card

**Technical**
- New folder `assets/sprites/` (one 24×24 PNG per animal), copied in by the Dockerfile
- `cards.py` draws the spawn sprite, collection and Dex (cards in each tier's style: Legendary and up glow, Secret has a rainbow border)

## 2026-12-04: big and small profiles, activity tracking (on `beta`)
- `/profile` is now the **big card**: everything from before, plus an activity section with all-time messages, voice time, a **daily streak** and a **30-day chart** of messages per day
- New `/rank`: a **small card** with name, rank, level, XP bar, messages, streak and animals
- **Activity tracking**: the bot counts messages and time in voice channels per person per day (UTC). Only the counts are saved, never what people write. The AFK channel doesn't count.
- `/leaderboard` has two new boards: 💬 messages and 🎙️ voice time, both over the last 7 days
- New `/serverstats`: messages, voice time and active members for today, 7 and 30 days, the busiest day and this week's top chatters and voice users
- New table `activity`, created automatically

## 2026-12-04: new look, profiles and levels (on `beta`)
**Profiles**
- `/profile [user]` shows a **profile card image**: avatar, level and XP bar, rank, bio, favorite animal, and stats (animals, catch score, points, fastest catch)
- `/customize` changes your card: a **bio**, an **accent colour** (10 named colours or any hex code), a **background theme** and your **favorite animal** (one you've caught)
- 8 themes. Midnight and Forest are free; Ocean, Sunset, Candy, Ember, Aurora and Cosmic unlock at levels 5, 10, 15, 20, 30 and 50

**Levels**
- Everyone earns **XP** per server: chatting (15–25 XP, at most once a minute), catching (10 XP for Common up to 250 for Cosmic) and receiving points (10 XP per point)
- Level-up messages show new levels, unlocked themes and roles. Admins choose where they go, or turn them off, with `/levels settings`; they can also turn off chat XP there
- Level roles: `/levels rewards add @role 10` gives a role at level 10. `/levels set` lets admins set someone's level

**New layouts**
- Spawns show the species, rarity tier with an icon, chance and reward; Legendary and rarer get a 🚨 alert
- Catches show score, XP, Dex progress and a 🆕 badge for a first catch
- `/collection` shows Dex progress and every rarity, with 🔒 for ones you haven't found yet
- `/leaderboard` has three boards: catches, levels and points, and shows your own rank
- `/points give`, `/points balance` (with progress to the next reward role) and `/points history` (received 📥 / given 📤) are redesigned
- New `/help` with every command

**Technical**
- New file `cards.py` draws the profile card with the Pillow library (added to `requirements.txt`), using the Inter font in `assets/fonts` (free license, `OFL.txt`)
- New tables `levels`, `level_config`, `level_reward_roles` and `profiles`, created automatically. Existing data isn't touched.

## 2026-12-04: beta test bot
- Added a second bot, **Leashbot Beta**, for trying out changes in a private test server before they reach the real bot
- New `beta` branch on GitHub, deployed by a new Railway environment `beta` with its own token and its own Volume
- Workflow: change `beta` → test → merge `beta` into `main`
- Documented the setup and the Discord invite settings in `docs/HOSTING.md`, with new troubleshooting entries (everything happens twice, wrong branch, shared Volume)

## 2026-12-04: points system
**Bot**
- New `/points` commands: a general points system where members give each other points for anything (helping, winning a game, a good meme…). These points are separate from the points you get for catching animals.
- `/points give @user [amount] [reason]`, `/points balance`, `/points leaderboard [all time / 7 days / 30 days]`, `/points history`
- Reacting to a message with the points emoji (⭐ by default) gives its author 1 point
- Rules against abuse: no giving to yourself or to bots, a daily giving limit (5) and a cooldown before giving to the same person again (1 hour)
- Each server picks its own name and emoji (karma 🔥, coins 🪙, …), limits, who can give and whether reactions count, with `/points config set`
- Reward roles: `/points rewards add @role 100` gives a role automatically at 100 points
- Admins can adjust anyone with `/points add` and `/points remove`

**Database**
- New tables `points_config`, `points_balances`, `points_log` and `points_reward_roles`. They are created automatically on startup; existing catches aren't touched.

**Discord settings**
- Reward roles need the **Manage Roles** permission, and the bot's role must be above the reward roles. New invite permissions: `268520448`.

## 2026-12-01: renamed to Leashbot
- The bot is now called **Leashbot**, and the GitHub repo is `the1er/leashbot` (it used to be `the1er/Dogbot`; GitHub redirects the old link)
- `/kennel` is now `/collection`, and `/dogdex` is now `/dex`
- The database file is still `dogbot.db` on purpose, so nobody's catches are lost
- Added troubleshooting for Railway after a repo rename, and for old command names that still show in Discord

## 2026-12-01: ready for more animals than dogs
**Bot**
- Animals are now "species" defined in `SPECIES_LIST` in `bot.py`. Each species has its own catch word and its own names for the 9 rarity tiers. Dogs are still the only species, and work exactly as before.
- Rarity chances and points moved into shared `TIERS` (Common → Cosmic). The dog names (Mutt → Cosmic Hound) didn't change.
- `/forcespawn` now takes an optional species and tier, instead of a dog rarity name
- `/kennel` groups catches by species. `/dogdex` lists every species with its catch word.
- Bot messages say "animals" instead of "dogs"

**Database**
- The `catches` table has a new `species` column. Existing databases are upgraded automatically the first time the new version starts, and every old catch becomes a dog. Points and leaderboards stay the same.

## 2026-12-01: design
- Added a pixel-art puppy logo (`assets/logo.png`, 520×520) for the bot's profile picture
- Added `tools/make_logo.py`, which generates the logo from an editable pixel grid

## 2026-12-01: first version, live on Railway
**Bot**
- Dogs spawn every 2–10 min in a channel set with `/setup`. Typing `woof` catches them.
- 9 rarities (Mutt → Cosmic Hound), with random real dog photos from dog.ceo
- Commands: `/setup`, `/stop`, `/forcespawn`, `/kennel`, `/leaderboard`, `/dogdex`
- SQLite database for per-server catches and fastest catch times

**Setup & hosting**
- Created the Discord application (Guild Install, permissions `84992`, Message Content Intent on)
- Code on GitHub: `the1er/Dogbot`
- Hosted on Railway with a Dockerfile and a Volume at `/data`

**Fixes**
- Upgraded discord.py 2.4.0 → 2.7.1 (the old version crashed on Python 3.13+)
- Removed `VOLUME` from the Dockerfile (Railway rejects it) and made the image create `/data`
- `DISCORD_TOKEN` now ignores surrounding quotes and spaces, and a pasted `DISCORD_TOKEN=` prefix
