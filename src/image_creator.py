"""
Creates a 1080x1350 Facebook post image.

Theme: Pitch Side News — deep navy (#0f2038) + bright green (#39c66b)

Layout (matches the "Post Design" mockup):
  ┌──────────────────────────────┐
  │ ╭● INTERNATIONAL╮            │  ← green pill, top-left
  │        Photo                 │  760 px, navy scrim fading in
  │                              │
  │  Headline over the photo     │  ← Caprasimo 56, white
  ├──────────────────────────────┤
  │ ▌ Brief description text…    │  ← green rule + #c9d3e0 body
  │                              │
  │ ─────────────────────────    │
  │   ⌁ PITCH SIDE NEWS ⌁        │  ← centred brand line
  └──────────────────────────────┘
"""

import os
from datetime import datetime
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from src.image_fetcher import fetch_story_image

# ── Canvas ─────────────────────────────────────────────────────────────────────
WIDTH   = 1080
HEIGHT  = 1350
PAD_X   = 44
PAD_TOP = 36
PAD_BOT = 40

# The photo is the flexible element: its height is whatever is left once the
# brief and the footer have taken theirs, so the canvas is always full. A fixed
# PHOTO_H left ~420 px of dead navy under a short brief.
PHOTO_H_MIN = 700          # never let a very long brief squash the photo
BRIEF_GAP   = 56           # breathing room between brief text and footer rule
FOOTER_H    = 32 + 36 + PAD_BOT   # hairline rule + brand line + bottom padding

# ── Brand colours ──────────────────────────────────────────────────────────────
NAVY   = (15, 32, 56)      # #0f2038
GREEN  = (57, 198, 107)    # #39c66b
WHITE  = (255, 255, 255)
BODY   = (201, 211, 224)   # #c9d3e0
RULE   = (46, 60, 82)      # navy + rgba(255,255,255,0.12)

# ── Fonts ──────────────────────────────────────────────────────────────────────
_FONT_DIR = os.path.join(os.path.dirname(__file__), "..", "fonts")
DISPLAY   = os.path.join(_FONT_DIR, "Caprasimo-Regular.ttf")
FIGTREE   = os.path.join(_FONT_DIR, "Figtree-Variable.ttf")
FIXTURE_BACKGROUND = os.path.join(
    os.path.dirname(__file__), "..", "assets", "fixture_background.jpg")

_FALLBACK = [
    "/usr/share/fonts/truetype/lato/Lato-Black.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def _display(size: int) -> ImageFont.FreeTypeFont:
    """Caprasimo — headline + brand wordmark."""
    if os.path.exists(DISPLAY):
        return ImageFont.truetype(DISPLAY, size)
    for path in _FALLBACK:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _body(size: int, weight: str = "Medium") -> ImageFont.FreeTypeFont:
    """Figtree variable font at the named weight."""
    if os.path.exists(FIGTREE):
        font = ImageFont.truetype(FIGTREE, size)
        font.set_variation_by_name(weight)
        return font
    for path in _FALLBACK:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _fit_contain(img: Image.Image, w: int, h: int) -> Image.Image:
    """Fit the complete source inside the photo area without crop or distortion."""
    if img.width <= 0 or img.height <= 0:
        return Image.new("RGB", (w, h), NAVY)

    scale = min(w / img.width, h / img.height)
    nw = max(1, round(img.width * scale))
    nh = max(1, round(img.height * scale))
    resized = img.convert("RGB").resize((nw, nh), Image.Resampling.LANCZOS)
    contained = Image.new("RGB", (w, h), NAVY)
    contained.paste(resized, ((w - nw) // 2, (h - nh) // 2))
    return contained


def _cover_blurred(img: Image.Image, w: int, h: int) -> Image.Image:
    """Create a blurred cover background; only this supporting layer may crop."""
    scale = max(w / img.width, h / img.height)
    nw = max(w, round(img.width * scale))
    nh = max(h, round(img.height * scale))
    resized = img.convert("RGB").resize((nw, nh), Image.Resampling.LANCZOS)
    left, top = (nw - w) // 2, (nh - h) // 2
    cropped = resized.crop((left, top, left + w, top + h))
    return cropped.filter(ImageFilter.GaussianBlur(radius=max(14, round(min(w, h) * 0.025))))


def _feathered_contain(img: Image.Image, w: int, h: int,
                       fade_top: bool = False) -> Image.Image:
    """Layer a sharp source over its blurred cover without any edge fade."""
    scale = min(w / img.width, h / img.height)
    nw = max(1, round(img.width * scale))
    nh = max(1, round(img.height * scale))
    left = (w - nw) // 2
    top = (h - nh) // 2
    sharp = img.convert("RGB").resize((nw, nh), Image.Resampling.LANCZOS)
    background = _cover_blurred(img, w, h)

    mask = Image.new("L", (w, h), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rectangle((left, top, left + nw - 1, top + nh - 1), fill=255)

    foreground = Image.new("RGB", (w, h), NAVY)
    foreground.paste(sharp, (left, top))
    return Image.composite(foreground, background, mask)


def _scrim(img: Image.Image, fade_top: bool = False,
        content_top: int = 0, fade_sides: bool = False,
        content_left: int = 0, content_width: int | None = None) -> Image.Image:
    """Fade the lower edge and conditionally fade source-facing edges."""
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw    = ImageDraw.Draw(overlay)
    h       = img.height
    content_width = content_width or img.width
    content_right = content_left + content_width - 1
    side_fade_width = max(1, round(content_width * 0.22))
    for y in range(h):
        t = y / (h - 1)
        top_fade_end = content_top + round((h - content_top * 2) * 0.22)
        if fade_top and content_top <= y <= top_fade_end:
            a = 0.85 * (1 - (y - content_top) / max(1, top_fade_end - content_top))
        elif t <= 0.45:
            a = 0.0
        elif t <= 0.88:
            a = 0.85 * (t - 0.45) / 0.43
        else:
            a = 0.85 + 0.15 * (t - 0.88) / 0.12
        for x in range(img.width):
            side_a = 0.0
            if fade_sides and content_left - side_fade_width <= x <= content_left:
                side_a = 0.85 * (x - content_left + side_fade_width) / side_fade_width
            elif fade_sides and content_right <= x <= content_right + side_fade_width:
                side_a = 0.85 * (content_right + side_fade_width - x) / side_fade_width
            draw.point((x, y), fill=NAVY + (int(max(a, side_a) * 255),))
    return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")


def _wrap(draw: ImageDraw.ImageDraw, text: str,
          font: ImageFont.FreeTypeFont, max_px: float) -> list[str]:
    lines, cur = [], []
    for word in text.split():
        if draw.textlength(" ".join(cur + [word]), font=font) <= max_px or not cur:
            cur.append(word)
        else:
            lines.append(" ".join(cur))
            cur = [word]
    if cur:
        lines.append(" ".join(cur))
    return lines


def _draw_lines(draw: ImageDraw.ImageDraw, x: int, top: int, lines: list[str],
                font: ImageFont.FreeTypeFont, line_h: int, fill) -> None:
    """Draw lines in CSS line-box fashion: glyphs vertically centred in line_h."""
    ascent, descent = font.getmetrics()
    offset = (line_h - (ascent + descent)) // 2
    for i, line in enumerate(lines):
        draw.text((x, top + i * line_h + offset), line, font=font, fill=fill)


def _pulse(draw: ImageDraw.ImageDraw, x: int, y: int, size: int = 18) -> None:
    """The heartbeat glyph flanking the brand name (24x24 viewBox, scaled)."""
    s = size / 24
    pts = [(4, 12), (8, 12), (11, 20), (15, 4), (18, 12), (22, 12)]
    draw.line([(x + px * s, y + py * s) for px, py in pts],
              fill=GREEN, width=max(2, round(2.75 * s)), joint="curve")


# ── Public API ─────────────────────────────────────────────────────────────────

def create_post_image(
    title:          str,
    brief_text:     str,
    category:       str,
    story:          dict,
    pexels_api_key: str = "",
    page_name:      str = "PITCH SIDE News",
) -> Image.Image:

    canvas = Image.new("RGB", (WIDTH, HEIGHT), NAVY)
    draw   = ImageDraw.Draw(canvas)

    # 1. Measure the brief first — the photo gets whatever height is left ───────
    d_font   = _body(26, "Medium")
    d_line_h = round(26 * 1.5)
    d_x      = PAD_X + 5 + 20
    d_lines  = _wrap(draw, brief_text, d_font, WIDTH - d_x - PAD_X)[:6]
    brief_h  = d_line_h * len(d_lines)
    photo_h  = max(PHOTO_H_MIN,
                   HEIGHT - FOOTER_H - BRIEF_GAP - brief_h - PAD_TOP)

    # 2. Photo + scrim ──────────────────────────────────────────────────────────
    bg_src = fetch_story_image(story, pexels_api_key)
    if bg_src is None:
        bg_src = Image.new("RGB", (WIDTH, photo_h), (20, 60, 20))
    contained_bg = _feathered_contain(bg_src, WIDTH, photo_h)
    scale = min(WIDTH / bg_src.width, photo_h / bg_src.height)
    content_width = round(bg_src.width * scale)
    content_top = (photo_h - round(bg_src.height * scale)) // 2
    content_left = (WIDTH - content_width) // 2
    canvas.paste(_scrim(
        contained_bg,
        fade_top=False,
        content_top=content_top,
        fade_sides=False,
    ), (0, 0))

    # 3. Category pill — top-left, green on navy text ───────────────────────────
    cat_font = _body(20, "ExtraBold")
    cat_text = category.upper()
    cat_w    = draw.textlength(cat_text, font=cat_font)
    pill     = [PAD_X, 44, PAD_X + 18 + 10 + 10 + cat_w + 22, 44 + 11 + 20 + 11]
    draw.rounded_rectangle(pill, radius=(pill[3] - pill[1]) / 2, fill=GREEN)
    dot_cx, dot_cy = PAD_X + 18 + 5, (pill[1] + pill[3]) / 2
    draw.ellipse([dot_cx - 5, dot_cy - 5, dot_cx + 5, dot_cy + 5], fill=NAVY)
    _draw_lines(draw, int(PAD_X + 18 + 10 + 10), int(pill[1] + 11),
                [cat_text], cat_font, 20, NAVY)

    # 4. Headline — Caprasimo, sitting on the bottom of the photo ───────────────
    h_font   = _display(56)
    h_line_h = round(56 * 1.12)
    h_lines  = _wrap(draw, title, h_font, WIDTH - PAD_X * 2)[:4]
    _draw_lines(draw, PAD_X, photo_h - 36 - h_line_h * len(h_lines),
                h_lines, h_font, h_line_h, WHITE)

    # 5. Brief description — green rule + body copy (measured in step 1) ────────
    d_top = photo_h + PAD_TOP
    draw.rounded_rectangle(
        [PAD_X, d_top, PAD_X + 5, d_top + d_line_h * len(d_lines)],
        radius=3, fill=GREEN,
    )
    _draw_lines(draw, d_x, d_top, d_lines, d_font, d_line_h, BODY)

    # 6. Brand line — centred above the bottom padding ──────────────────────────
    b_font   = _display(26)
    b_line_h = 36
    b_top    = HEIGHT - PAD_BOT - b_line_h
    draw.line([(PAD_X, b_top - 32), (WIDTH - PAD_X, b_top - 32)], fill=RULE, width=1)

    # "PITCH SIDE NEWS" with the middle word in green
    words  = page_name.upper().split()
    parts  = [(w, GREEN if w in ("SIDE", "NEWS") and i == 1 else WHITE)
              for i, w in enumerate(words)]
    space  = draw.textlength(" ", font=b_font)
    text_w = sum(draw.textlength(w, font=b_font) for w, _ in parts) + space * (len(parts) - 1)

    x = (WIDTH - text_w) / 2
    for word, colour in parts:
        _draw_lines(draw, int(x), b_top, [word], b_font, b_line_h, colour)
        x += draw.textlength(word, font=b_font) + space

    icon_y = b_top + (b_line_h - 18) // 2
    _pulse(draw, int((WIDTH - text_w) / 2 - 14 - 18), icon_y)
    _pulse(draw, int((WIDTH + text_w) / 2 + 14), icon_y)

    # ponytail: no 36px corner radius — JPEG has no alpha and Facebook rounds
    # the post card itself. Add here only if we ever emit PNG.
    return canvas


def create_fixture_schedule_image(
    fixtures: list[dict],
    schedule_date: str,
    page_name: str = "PITCH SIDE NEWS",
) -> Image.Image:
    """Render one branded roundup graphic with every match over a stadium photo."""
    if not fixtures:
        raise ValueError("Cannot create a fixture schedule graphic with no matches.")

    local_tz = ZoneInfo("Asia/Kathmandu")
    width = WIDTH
    margin = PAD_X
    header_h = 250
    footer_h = 100
    min_row_h = 74
    height = max(HEIGHT, header_h + len(fixtures) * min_row_h + footer_h)
    footer_y = height - footer_h
    available_h = footer_y - header_h
    card_gap = 24
    if len(fixtures) <= 8:
        card_h = min(130, max(66,
            (available_h - card_gap * (len(fixtures) - 1)) // len(fixtures)))
        group_h = len(fixtures) * card_h + (len(fixtures) - 1) * card_gap
        group_top = header_h + (available_h - group_h) // 2
        slot_h = card_h + card_gap
    else:
        slot_h = available_h / len(fixtures)
        card_h = min(130, max(66, int(slot_h - 12)))
        group_top = header_h

    if not os.path.isfile(FIXTURE_BACKGROUND):
        raise RuntimeError(f"Fixture background image is missing: {FIXTURE_BACKGROUND}")
    with Image.open(FIXTURE_BACKGROUND) as source:
        background = source.convert("RGB")
    scale = max(width / background.width, height / background.height)
    resized = background.convert("RGB").resize(
        (round(background.width * scale), round(background.height * scale)),
        Image.Resampling.LANCZOS,
    )
    left = (resized.width - width) // 2
    top = (resized.height - height) // 2
    photo = resized.crop((left, top, left + width, top + height))
    canvas = Image.blend(photo, Image.new("RGB", (width, height), NAVY), 0.45)
    draw = ImageDraw.Draw(canvas)

    # Simple graphic treatment keeps every matchup legible without unrelated stock photography.
    draw.rectangle((0, 0, width, 14), fill=GREEN)
    label_font = _body(20, "ExtraBold")
    title_font = _display(62)
    sub_font = _body(25, "SemiBold")
    _draw_lines(draw, margin, 48, ["PITCH SIDE • FIXTURES"], label_font, 28, GREEN)
    _draw_lines(draw, margin, 86, ["UPCOMING FIXTURES"], title_font, 72, WHITE)
    day = datetime.strptime(schedule_date, "%Y-%m-%d").strftime("%A, %d %B %Y").upper()
    _draw_lines(draw, margin, 172, [f"{day}  •  NEXT 24 HOURS  •  NEPAL TIME"],
                sub_font, 34, BODY)
    draw.line((margin, 222, width - margin, 222), fill=RULE, width=2)

    schedule_day = datetime.strptime(schedule_date, "%Y-%m-%d").date()
    comp_font = _body(18, "Bold")
    for index, fixture in enumerate(fixtures):
        if len(fixtures) <= 8:
            y = group_top + index * slot_h
        else:
            slot_top = header_h + index * slot_h
            y = round(slot_top + (slot_h - card_h) / 2)
        card = (margin, y, width - margin, y + card_h)
        draw.rounded_rectangle(card, radius=12, fill=(22, 43, 69))

        kickoff = datetime.fromisoformat(fixture["kickoff"].replace("Z", "+00:00"))
        local_kickoff = kickoff.astimezone(local_tz)
        time_label = local_kickoff.strftime("%H:%M")
        if local_kickoff.date() != schedule_day:
            time_label = local_kickoff.strftime("%a %H:%M")
        shown_time_font = _body(18 if len(time_label) > 5 else 23, "Bold")
        _draw_lines(draw, margin + 16, y + 20, [time_label], shown_time_font, 32, GREEN)

        text_x = margin + 145
        text_w = width - margin - text_x - 18
        text_top = y + max(4, (card_h - 58) // 2)
        _draw_lines(draw, text_x, text_top, [fixture["category"].upper()],
                    comp_font, 25, BODY)

        matchup = f"{fixture['home']}  vs  {fixture['away']}"
        size = 27
        matchup_font = _body(size, "Bold")
        while draw.textlength(matchup, font=matchup_font) > text_w and size > 18:
            size -= 1
            matchup_font = _body(size, "Bold")
        _draw_lines(draw, text_x, text_top + 26, [matchup], matchup_font, 32, WHITE)

    draw.line((margin, footer_y, width - margin, footer_y), fill=RULE, width=2)
    brand_font = _display(28)
    brand = page_name.upper()
    brand_w = draw.textlength(brand, font=brand_font)
    _draw_lines(draw, int((width - brand_w) / 2), footer_y + 30,
                [brand], brand_font, 38, WHITE)
    return canvas


def create_result_scorecard(result: dict, page_name: str = "PITCH SIDE NEWS") -> Image.Image:
    """Render a final-score card using the fixture stadium background and live team badges."""
    width, height = WIDTH, HEIGHT
    if not os.path.isfile(FIXTURE_BACKGROUND):
        raise RuntimeError(f"Fixture background image is missing: {FIXTURE_BACKGROUND}")
    with Image.open(FIXTURE_BACKGROUND) as source:
        background = source.convert("RGB")
    scale = max(width / background.width, height / background.height)
    background = background.resize((round(background.width * scale), round(background.height * scale)),
                                   Image.Resampling.LANCZOS)
    left = (background.width - width) // 2
    top = (background.height - height) // 2
    canvas = Image.blend(background.crop((left, top, left + width, top + height)),
                         Image.new("RGB", (width, height), NAVY), 0.48)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, width, 15), fill=GREEN)
    margin = 50
    brand_font = _body(26, "ExtraBold")
    title_font = _display(86)
    comp_font = _body(34, "Bold")
    score_font = _display(116)
    detail_font = _body(30, "SemiBold")
    _draw_lines(draw, margin, 52, ["MATCH RESULT"], brand_font, 36, GREEN)
    _draw_lines(draw, margin, 135, ["FULL TIME"], title_font, 98, WHITE)
    competition_y = 252
    if result.get("demo"):
        sample_font = _body(20, "ExtraBold")
        _draw_lines(draw, margin, 245, ["SAMPLE ONLY · NOT A REAL RESULT"],
                    _body(24, "ExtraBold"), 32, GREEN)
        competition_y = 285
    _draw_lines(draw, margin, competition_y, [result["competition"].upper()], comp_font, 42, BODY)
    venue = result.get("match_details", {}).get("venue", "")
    venue_parts = [venue, result.get("match_details", {}).get("city", ""),
                   result.get("match_details", {}).get("country", "")]
    venue_label = " · ".join(part for part in venue_parts if part)
    if venue_label:
        venue_font = _body(28, "SemiBold")
        while draw.textlength(venue_label, font=venue_font) > width - margin * 2 and venue_font.size > 16:
            venue_font = _body(venue_font.size - 1, "SemiBold")
        _draw_lines(draw, margin, competition_y + 42, [venue_label], venue_font, 34, WHITE)

    # Translucent score panel keeps both short and long club names readable.
    panel = (margin, 390, width - margin, 925)
    draw.rounded_rectangle(panel, radius=22, fill=(13, 28, 50))
    home, away = result["home"], result["away"]
    # Green divider separates the team areas and ends before the score row.
    draw.rounded_rectangle((536, 465, 544, 716), radius=4, fill=GREEN)
    _draw_team_badge(canvas, home.get("logo", ""), 300, 545, home.get("name", ""))
    _draw_team_badge(canvas, away.get("logo", ""), 780, 545, away.get("name", ""))
    label_font = _body(32, "Bold")
    home_score, away_score = int(home.get("score", 0)), int(away.get("score", 0))
    if result.get("status") == "PEN" and home.get("shootout") is not None and away.get("shootout") is not None:
        home_score, away_score = int(home["shootout"]), int(away["shootout"])
    winner_side = "home" if home_score > away_score else "away" if away_score > home_score else ""
    for team, x in ((home, 300), (away, 780)):
        name = team["name"]
        size = 35
        font = _body(size, "Bold")
        while draw.textlength(name, font=font) > 330 and size > 20:
            size -= 1
            font = _body(size, "Bold")
        _draw_lines(draw, int(x - draw.textlength(name, font=font) / 2), 680,
                    [name], font, 42, WHITE)
    if winner_side:
        winner_x = 300 if winner_side == "home" else 780
        tag_font = _body(19, "ExtraBold")
        tag_text = "WINNER"
        tag_width = draw.textlength(tag_text, font=tag_font) + 24
        tag_box = (winner_x - tag_width / 2, 445, winner_x + tag_width / 2, 477)
        draw.rounded_rectangle(tag_box, radius=10, fill=GREEN)
        draw.text((winner_x - draw.textlength(tag_text, font=tag_font) / 2, 450),
                  tag_text, font=tag_font, fill=NAVY)
    score_text = f"{home['score']}  –  {away['score']}"
    score_w = draw.textlength(score_text, font=score_font)
    _draw_lines(draw, int((width - score_w) / 2), 750, [score_text], score_font, 122, WHITE)

    mode = result.get("status", "FT")
    mode_label = {"PEN": "AFTER PENALTIES", "AET": "AFTER EXTRA TIME"}.get(mode, "FULL TIME")
    mode_w = draw.textlength(mode_label, font=label_font)
    _draw_lines(draw, int((width - mode_w) / 2), 865, [mode_label], label_font, 36, GREEN)

    detail_y = 980
    if mode == "PEN" and home.get("shootout") is not None and away.get("shootout") is not None:
        pens = f"PENALTIES  {home['shootout']} – {away['shootout']}"
        tw = draw.textlength(pens, font=detail_font)
        _draw_lines(draw, int((width - tw) / 2), 920, [pens], detail_font, 40, GREEN)
    halves = [home.get("halftime"), away.get("halftime")]
    if all(value is not None for value in halves):
        halftime = f"HALF TIME  {halves[0]} – {halves[1]}"
        tw = draw.textlength(halftime, font=detail_font)
        _draw_lines(draw, int((width - tw) / 2), detail_y, [halftime], detail_font, 40, BODY)
        detail_y += 54
    scorers = result.get("scorers") or []
    if scorers:
        columns = ([], [])
        for scorer_index, item in enumerate(scorers):
            if isinstance(item, dict):
                line, side = item.get("text", ""), item.get("team", "")
                side = str(side).casefold()
                col = 0 if side == "home" or side == home.get("name", "").casefold() else 1
            else:
                line, col = str(item), scorer_index % 2
            line = line.replace("⚽", "").replace("′", " min").strip()
            columns[col].append(line)
        font_size = 26
        wrapped = None
        while font_size >= 14:
            font = _body(font_size, "SemiBold")
            wrapped = []
            for entries in columns:
                out = []
                for line in entries:
                    words, row = line.split(), ""
                    for word in words:
                        candidate = f"{row} {word}".strip()
                        if row and draw.textlength(candidate, font=font) > 445:
                            out.append(row); row = word
                        else:
                            row = candidate
                    if row: out.append(row)
                wrapped.append(out)
            if max((len(c) for c in wrapped), default=0) * (font_size + 8) <= 220:
                break
            font_size -= 2
        font = _body(font_size, "SemiBold")
        for col, rows in enumerate(wrapped or []):
            x = 72 if col == 0 else 552
            for row, line in enumerate(rows):
                _draw_lines(draw, x, detail_y + row * (font_size + 8), [line], font,
                            font_size + 6, WHITE)
    draw.line((margin, 1280, width - margin, 1280), fill=RULE, width=2)
    brand_w = draw.textlength(page_name.upper(), font=_display(28))
    _draw_lines(draw, int((width - brand_w) / 2), 1290,
                [page_name.upper()], _display(28), 38, WHITE)
    return canvas


def _draw_team_badge(canvas: Image.Image, url: str, center_x: int, center_y: int,
                     team_name: str = "") -> None:
    """Fetch and draw a team badge; use a neutral initial if the provider omits it."""
    size = 132
    badge = None
    if url:
        try:
            import requests
            from io import BytesIO
            response = requests.get(url, timeout=12)
            response.raise_for_status()
            with Image.open(BytesIO(response.content)) as source:
                badge = source.convert("RGBA")
                badge.thumbnail((size - 12, size - 12), Image.Resampling.LANCZOS)
        except Exception as exc:
            print(f"  [result graphic] Could not load team badge: {exc}")
    draw = ImageDraw.Draw(canvas)
    draw.ellipse((center_x - size // 2, center_y - size // 2,
                  center_x + size // 2, center_y + size // 2), fill=(245, 247, 250))
    if badge:
        canvas.paste(badge, (center_x - badge.width // 2, center_y - badge.height // 2), badge)
    elif team_name:
        initials = "".join(part[0] for part in team_name.split()[:2]).upper()
        font = _body(38, "ExtraBold")
        draw.text((center_x - draw.textlength(initials, font=font) / 2, center_y - 23),
                  initials, font=font, fill=NAVY)


def save_image(img: Image.Image, path: str) -> None:
    img.save(path, format="JPEG", quality=95, optimize=True)


def _demo() -> None:
    """Renders with no network image and checks the canvas has no dead band.

    The bug this guards: PHOTO_H was fixed, so a short brief left ~420 px of
    empty navy between the brief and the footer. The photo now flexes, so the
    band just above the footer rule must always be photo, never bare navy.
    """
    short = "Two lines of brief copy, the common case for a BBC summary line."
    long  = ("A far longer brief that wraps to five or six lines so the photo "
             "has to give up height to make room for it, which is the other end "
             "of the range and the case that used to overflow the footer rule "
             "instead of leaving a gap above it, both of which look broken.")

    for name, brief in (("short", short), ("long", long)):
        img = create_post_image(
            title      = "'Best host in the world': Mexico keep spirits up after England heartbreak",
            brief_text = brief,
            category   = "International",
            story      = {"title": "", "description": ""},
        )
        assert img.size == (WIDTH, HEIGHT), img.size
        assert img.getpixel((5, HEIGHT - 5)) == NAVY, "bottom band should be navy"

        # Walk up from the footer rule: the first non-navy row is the photo
        # bottom. A fixed PHOTO_H put it ~420 px up; it should now be snug.
        rule_y = HEIGHT - PAD_BOT - 36 - 32
        y = rule_y - 1
        while y > 0 and img.getpixel((WIDTH // 2, y)) == NAVY:
            y -= 1
        gap = rule_y - y
        assert gap < 320, f"{name}: {gap}px of dead space above the footer"
        print(f"  {name} brief → photo bottom {gap}px above the rule")

    save_image(img, "design_check.jpg")
    print("ok → design_check.jpg")


if __name__ == "__main__":
    _demo()
