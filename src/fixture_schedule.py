"""Daily snapshot and Facebook roundup for the next 24 hours of fixtures."""

from __future__ import annotations

import json
import os
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from src.graph_poster import post_photo
from src.image_creator import create_fixture_schedule_image
from src.match_fetcher import fetch_fixtures

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATE_FILE = PROJECT_ROOT / "daily_fixtures.json"
LOCAL_TZ = ZoneInfo("Asia/Kathmandu")
SNAPSHOT_TIME = time(7, 30)
PUBLISH_TIME = time(8, 0)


def _empty_state() -> dict:
    return {"schema": 1, "days": {}}


def _load_state() -> dict:
    if not STATE_FILE.exists():
        return _empty_state()
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("Cannot read daily_fixtures.json; refusing to risk a duplicate post.") from exc
    if not isinstance(state, dict) or state.get("schema") != 1 or not isinstance(state.get("days"), dict):
        raise RuntimeError("Invalid daily_fixtures.json; refusing to risk a duplicate post.")
    return state


def _save_state(state: dict) -> None:
    state["days"] = dict(sorted(state["days"].items())[-45:])
    temp_file = STATE_FILE.with_suffix(".json.tmp")
    temp_file.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    temp_file.replace(STATE_FILE)


def _caption(fixtures: list[dict], window_start: datetime,
             window_end: datetime) -> str:
    start = window_start.astimezone(LOCAL_TZ)
    end = window_end.astimezone(LOCAL_TZ)
    lines = [
        f"⚽ FIXTURES — {start.strftime('%A, %d %B %Y')}",
        "Every scheduled match in the next 24 hours. Times are Nepal Time (NPT).",
        "",
    ]
    for fixture in fixtures:
        kickoff = datetime.fromisoformat(fixture["kickoff"].replace("Z", "+00:00"))
        local_kickoff = kickoff.astimezone(LOCAL_TZ)
        time_label = local_kickoff.strftime("%H:%M")
        if local_kickoff.date() != start.date():
            time_label = local_kickoff.strftime("%a %H:%M")
        lines.extend([
            f"{time_label} NPT · {fixture['category']}",
            f"{fixture['home']} vs {fixture['away']}",
            "",
        ])
    lines.extend([
        "Which match are you looking forward to?",
        "#Football #Fixtures #FootballNews",
        "📰 Source: ESPN",
    ])
    return "\n".join(lines)


def run_daily_fixture_schedule(now: datetime | None = None) -> bool:
    """Snapshot at 07:30 and publish the single roundup at 08:00 Nepal time."""
    now = now or datetime.now(LOCAL_TZ)
    if now.tzinfo is None:
        raise ValueError("Fixture scheduler requires a timezone-aware datetime.")
    local_now = now.astimezone(LOCAL_TZ)
    if local_now.time().replace(tzinfo=None) < SNAPSHOT_TIME:
        return False

    snapshot_date = local_now.date().isoformat()
    state = _load_state()
    record = state["days"].get(snapshot_date)
    changed = False

    if record is None:
        # Anchor the range to the scheduled collection time, even if a workflow
        # handoff or brief outage makes the first check run a little late.
        window_start = datetime.combine(local_now.date(), SNAPSHOT_TIME, tzinfo=LOCAL_TZ)
        window_end = window_start + timedelta(hours=24)
        fixtures = fetch_fixtures(window_start, window_end)
        record = {
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
            "fixtures": fixtures,
            "status": "ready" if fixtures else "empty",
            "post_id": None,
        }
        state["days"][snapshot_date] = record
        _save_state(state)
        changed = True
        print(f"🗓️  Saved {len(fixtures)} fixtures for {snapshot_date} (Nepal time).")

    if local_now.time().replace(tzinfo=None) < PUBLISH_TIME:
        return changed
    if record["status"] == "empty":
        print(f"🗓️  No fixtures in the 24-hour window for {snapshot_date}; nothing to publish.")
        return changed
    if record["status"] == "published":
        return changed

    window_start = datetime.fromisoformat(record["window_start"])
    window_end = datetime.fromisoformat(record["window_end"])
    fixtures = record["fixtures"]
    caption = _caption(fixtures, window_start, window_end)
    image = create_fixture_schedule_image(
        fixtures=fixtures,
        schedule_date=snapshot_date,
        page_name=os.getenv("PAGE_NAME", "PITCH SIDE NEWS"),
    )
    print(f"🗓️  Publishing one roundup with {len(fixtures)} fixtures…")
    record["post_id"] = post_photo(caption, image)
    record["status"] = "published"
    record["published_at"] = local_now.isoformat()
    _save_state(state)
    print("✅  Daily fixture roundup published.")
    return True
