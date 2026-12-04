"""
Draws the /profile card as a PNG image (with Pillow).

Everything here is plain drawing code: it gets a ProfileData with all the numbers already worked out
and returns the image bytes. bot.py does the Discord and database parts.
"""

import io
import math
import random
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_DIR = Path(__file__).parent / "assets" / "fonts"
S = 2                      # draw at 2x size so edges and text look sharp
W, H = 1000, 400           # card size in "normal" pixels (the PNG is W*S by H*S)


# --------------------------------------------------------------------------- #
# Themes: backgrounds people can pick with /profile edit. Higher levels unlock more.
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Theme:
    key: str               # saved in the database, don't change once people use it
    name: str
    unlock_level: int
    top: str               # gradient colours (hex)
    bottom: str
    pattern: str = ""      # "", "paws", "stars" or "dots"


THEMES = [
    Theme("midnight", "Midnight", 0,  "#1d1e3a", "#3b2c5e", "paws"),
    Theme("forest",   "Forest",   0,  "#0e3b2c", "#22744c", "paws"),
    Theme("ocean",    "Ocean",    5,  "#0a3a8c", "#1aa3c8", "dots"),
    Theme("sunset",   "Sunset",   10, "#e8505b", "#f9b16e", ""),
    Theme("candy",    "Candy",    15, "#f37fb0", "#9d8df1", "dots"),
    Theme("ember",    "Ember",    20, "#2a0d0d", "#b8321f", "dots"),
    Theme("aurora",   "Aurora",   30, "#04b49a", "#7d55c7", "stars"),
    Theme("cosmic",   "Cosmic",   50, "#0b0a24", "#33286b", "stars"),
]
THEME_LOOKUP = {t.key: t for t in THEMES}
DEFAULT_THEME = "midnight"


@dataclass
class ProfileData:
    display_name: str
    username: str
    avatar: bytes | None       # PNG/JPEG bytes of the avatar, or None
    bio: str
    accent: int                # 0xRRGGBB
    theme: str
    level: int
    xp_into_level: int
    xp_for_level: int
    level_rank: int | None
    animals: int
    catch_score: int
    points: int
    points_name: str
    fastest: float | None
    dex_found: int
    dex_total: int
    favorite: tuple[str, str, int] | None = None   # (animal name, tier label, tier colour)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    """weight: Regular, Medium, Bold or ExtraBold. size in normal pixels."""
    key = (weight, size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(str(FONT_DIR / f"Inter-{weight}.otf"), size * S)
    return _font_cache[key]


def rgb(value) -> tuple[int, int, int]:
    if isinstance(value, int):
        return (value >> 16) & 255, (value >> 8) & 255, value & 255
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def p(*values):
    """Scale normal-pixel coordinates to the 2x drawing size."""
    return tuple(v * S for v in values)


def clean_text(text: str) -> str:
    """The font has no emoji or Asian characters; drop them instead of drawing empty boxes."""
    return "".join(c for c in text if ord(c) < 0x2190).strip()


def fit(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int) -> str:
    """Shortens text with … so it fits in max_width (normal pixels)."""
    if draw.textlength(text, font=fnt) <= max_width * S:
        return text
    while text and draw.textlength(text + "…", font=fnt) > max_width * S:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(draw, text: str, fnt, max_width: int, max_lines: int) -> list[str]:
    words, lines, line = text.split(), [], ""
    for word in words:
        test = f"{line} {word}".strip()
        if draw.textlength(test, font=fnt) <= max_width * S:
            line = test
        else:
            if line:
                lines.append(line)
            line = word
        if len(lines) == max_lines:
            break
    if line and len(lines) < max_lines:
        lines.append(line)
    if len(lines) == max_lines and " ".join(lines) != " ".join(words):
        lines[-1] = fit(draw, lines[-1] + " …", fnt, max_width)
    return lines


def short_number(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 10_000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return f"{n:,}"


def gradient(theme: Theme) -> Image.Image:
    """Diagonal gradient from the theme's top colour to its bottom colour."""
    w, h = p(W, H)
    small = Image.new("RGB", (64, 26))
    top, bottom = rgb(theme.top), rgb(theme.bottom)
    for x in range(64):
        for y in range(26):
            t = min(1.0, (x / 63) * 0.45 + (y / 25) * 0.55)
            small.putpixel((x, y), tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    return small.resize((w, h), Image.BICUBIC).convert("RGBA")


def draw_pattern(img: Image.Image, theme: Theme):
    if not theme.pattern:
        return
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rnd = random.Random(theme.key)  # same pattern every time for the same theme
    if theme.pattern == "paws":
        for _ in range(14):
            x, y, r = rnd.randint(0, W), rnd.randint(0, H), rnd.randint(9, 16)
            angle = rnd.uniform(-0.6, 0.6)
            fill = (255, 255, 255, 14)
            d.ellipse(p(x - r, y - r * 0.8, x + r, y + r * 0.9), fill=fill)
            for i, (dx, dy) in enumerate([(-1.15, -1.2), (-0.4, -1.75), (0.4, -1.75), (1.15, -1.2)]):
                tx = x + (dx * math.cos(angle) - dy * math.sin(angle)) * r
                ty = y + (dx * math.sin(angle) + dy * math.cos(angle)) * r
                tr = r * 0.38
                d.ellipse(p(tx - tr, ty - tr, tx + tr, ty + tr), fill=fill)
    elif theme.pattern == "dots":
        for gx in range(0, W + 40, 40):
            for gy in range(0, H + 40, 40):
                d.ellipse(p(gx - 2, gy - 2, gx + 2, gy + 2), fill=(255, 255, 255, 18))
    elif theme.pattern == "stars":
        for _ in range(90):
            x, y = rnd.randint(0, W), rnd.randint(0, H)
            r = rnd.choice([1, 1, 1, 1.5, 2])
            d.ellipse(p(x - r, y - r, x + r, y + r), fill=(255, 255, 255, rnd.randint(60, 170)))
    img.alpha_composite(layer)


def circle_avatar(data: bytes | None, size: int, accent) -> Image.Image:
    size_px = size * S
    if data:
        try:
            av = Image.open(io.BytesIO(data)).convert("RGBA").resize((size_px, size_px), Image.LANCZOS)
        except Exception:
            av = None
    else:
        av = None
    if av is None:  # no avatar: a plain circle in the accent colour
        av = Image.new("RGBA", (size_px, size_px), rgb(accent) + (255,))
    mask = Image.new("L", (size_px * 2, size_px * 2), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size_px * 2, size_px * 2), fill=255)
    av.putalpha(mask.resize((size_px, size_px), Image.LANCZOS))
    return av


def panel(d: ImageDraw.ImageDraw, box, radius=16, alpha=70):
    d.rounded_rectangle(p(*box), radius=radius * S, fill=(0, 0, 0, alpha))


# --------------------------------------------------------------------------- #
# The card
# --------------------------------------------------------------------------- #
def render_profile(data: ProfileData) -> bytes:
    theme = THEME_LOOKUP.get(data.theme, THEME_LOOKUP[DEFAULT_THEME])
    accent = rgb(data.accent)
    img = gradient(theme)
    draw_pattern(img, theme)

    ui = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ui)
    white = (255, 255, 255, 255)
    soft = (255, 255, 255, 185)
    faint = (255, 255, 255, 120)

    # ----- left column: avatar, level badge, favourite animal ----- #
    panel(d, (24, 24, 236, 376), radius=22, alpha=55)
    d.ellipse(p(42, 38, 218, 214), fill=accent + (255,))                    # accent ring
    d.ellipse(p(48, 44, 212, 208), fill=(20, 20, 30, 255))
    lvl_text = f"LEVEL {data.level}"
    f_lvl = font("ExtraBold", 22)
    tw = d.textlength(lvl_text, font=f_lvl) / S
    d.rounded_rectangle(p(130 - tw / 2 - 18, 196, 130 + tw / 2 + 18, 234), radius=19 * S, fill=accent + (255,))
    text_col = (20, 20, 30, 255) if sum(accent) > 520 else white            # dark text on light colours
    d.text(p(130, 215), lvl_text, font=f_lvl, fill=text_col, anchor="mm")

    d.text(p(130, 266), "FAVORITE", font=font("Bold", 13), fill=faint, anchor="mm")
    if data.favorite:
        name, tier, tier_color = data.favorite
        d.text(p(130, 294), fit(d, clean_text(name), font("Bold", 22), 190), font=font("Bold", 22), fill=white, anchor="mm")
        f_tier = font("Bold", 14)
        tw = d.textlength(tier.upper(), font=f_tier) / S
        d.rounded_rectangle(p(130 - tw / 2 - 12, 314, 130 + tw / 2 + 12, 340), radius=13 * S, fill=rgb(tier_color) + (255,))
        d.text(p(130, 327), tier.upper(), font=f_tier, fill=white, anchor="mm")
    else:
        d.text(p(130, 300), "Not picked yet", font=font("Medium", 17), fill=faint, anchor="mm")
        d.text(p(130, 326), "/customize", font=font("Medium", 15), fill=faint, anchor="mm")

    # ----- right side: name, info, bio ----- #
    x0, right = 268, 970
    name = clean_text(data.display_name) or clean_text(data.username) or "Player"
    d.text(p(x0, 34), fit(d, name, font("ExtraBold", 42), right - x0), font=font("ExtraBold", 42), fill=white)
    info = f"@{clean_text(data.username)}"
    if data.level_rank:
        info += f"  ·  Rank #{data.level_rank}"
    info += f"  ·  Dex {data.dex_found}/{data.dex_total}"
    d.text(p(x0, 92), fit(d, info, font("Medium", 19), right - x0), font=font("Medium", 19), fill=soft)

    bio = clean_text(data.bio) or "No bio yet. Add one with /customize."
    for i, line in enumerate(wrap(d, bio, font("Regular", 19), right - x0, 2)):
        d.text(p(x0, 132 + i * 27), line, font=font("Regular", 19), fill=white if data.bio else faint)

    # ----- XP bar ----- #
    bar_y = 216
    d.text(p(x0, bar_y), f"Level {data.level}", font=font("Bold", 17), fill=white)
    xp_text = f"{data.xp_into_level:,} / {data.xp_for_level:,} XP"
    d.text(p(right, bar_y), xp_text, font=font("Medium", 17), fill=soft, anchor="ra")
    d.rounded_rectangle(p(x0, bar_y + 28, right, bar_y + 50), radius=11 * S, fill=(0, 0, 0, 90))
    frac = max(0.0, min(1.0, data.xp_into_level / max(1, data.xp_for_level)))
    if frac > 0:
        fill_right = x0 + max(22, (right - x0) * frac)
        d.rounded_rectangle(p(x0, bar_y + 28, fill_right, bar_y + 50), radius=11 * S, fill=accent + (255,))

    # ----- stat boxes ----- #
    stats = [
        ("ANIMALS", short_number(data.animals)),
        ("CATCH SCORE", short_number(data.catch_score)),
        (clean_text(data.points_name).upper()[:14] or "POINTS", short_number(data.points)),
        ("FASTEST", f"{data.fastest:.2f}s" if data.fastest else "—"),
    ]
    gap = 12
    box_w = (right - x0 - gap * (len(stats) - 1)) / len(stats)
    for i, (label, value) in enumerate(stats):
        bx = x0 + i * (box_w + gap)
        panel(d, (bx, 290, bx + box_w, 376), radius=14, alpha=75)
        d.text(p(bx + box_w / 2, 314), label, font=font("Bold", 12), fill=faint, anchor="mm")
        d.text(p(bx + box_w / 2, 348), fit(d, value, font("ExtraBold", 28), box_w - 16),
               font=font("ExtraBold", 28), fill=white, anchor="mm")

    img.alpha_composite(ui)
    img.alpha_composite(circle_avatar(data.avatar, 160, data.accent), p(50, 46))

    # rounded corners on the whole card
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *img.size), radius=28 * S, fill=255)
    img.putalpha(mask)

    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()
