# Changelog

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
