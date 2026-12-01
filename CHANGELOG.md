# Changelog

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
