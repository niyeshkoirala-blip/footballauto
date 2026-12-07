"""Fixtures and final scores from ESPN's public scoreboard API."""

import os
import time
from datetime import datetime, timedelta, timezone

import requests

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/scoreboard"

# ESPN league slug → category name. These must match the keys in
# content_formatter.CATEGORY_HASHTAGS so match posts get the right tags.
LEAGUES = {
    "eng.1":          "Premier League",
    "esp.1":          "La Liga",
    "ger.1":          "Bundesliga",
    "ita.1":          "Serie A",
    "fra.1":          "Ligue 1",
    "uefa.champions": "Champions League",
}

CACHE_TTL = 60           # short cache for the legacy broad scoreboard lookup
_cache: tuple[float, list] = (0.0, [])
_monitored_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}


def _fetch(league: str, date: str, strict: bool = False) -> list[dict]:
    """Fetch one league's scoreboard for a single UTC date."""
    try:
        r = requests.get(SCOREBOARD.format(league=league),
                         params={"dates": date}, timeout=15)
        r.raise_for_status()
        events = r.json().get("events") or []
    except Exception as e:                     # network hiccup must not kill a poll
        print(f"  [match_fetcher] {league}: {e}")
        if strict:
            raise
        return []

    for event in events:
        event["_category"] = LEAGUES[league]
    return events


def _all_events(now: datetime) -> list[dict]:
    """Yesterday through tomorrow across every tracked league, cached."""
    global _cache
    if time.time() - _cache[0] < CACHE_TTL:
        return _cache[1]

    # ESPN's scoreboard accepts one date per request; date ranges return HTTP 400.
    dates = [(now + timedelta(days=offset)).strftime("%Y%m%d")
             for offset in (-1, 0, 1)]
    events = []
    seen_ids = set()
    for date in dates:
        for league in LEAGUES:
            for event in _fetch(league, date):
                if event["id"] not in seen_ids:
                    seen_ids.add(event["id"])
                    events.append(event)
    _cache = (time.time(), events)
    return events


def fetch_fixtures(window_start: datetime, window_end: datetime) -> list[dict]:
    """Fetch all scheduled matches whose kick-off falls inside a time window."""
    if window_start.tzinfo is None or window_end.tzinfo is None:
        raise ValueError("Fixture window datetimes must include a timezone.")
    start = window_start.astimezone(timezone.utc)
    end = window_end.astimezone(timezone.utc)
    if end <= start:
        raise ValueError("Fixture window end must be after its start.")

    dates = []
    day = start.date()
    while day <= end.date():
        dates.append(day.strftime("%Y%m%d"))
        day += timedelta(days=1)

    fixtures = []
    seen_ids = set()
    for date in dates:
        for league in LEAGUES:
            for event in _fetch(league, date, strict=True):
                event_id = event.get("id")
                if not event_id or event_id in seen_ids:
                    continue
                seen_ids.add(event_id)
                try:
                    status = event["competitions"][0]["status"]["type"]
                    kickoff = datetime.fromisoformat(event["date"].replace("Z", "+00:00"))
                    kickoff = kickoff.astimezone(timezone.utc)
                    if status.get("completed") or status.get("state") != "pre":
                        continue
                    if not start <= kickoff < end:
                        continue
                    home, away = _sides(event)
                    fixtures.append({
                        "id": event_id,
                        "league": next(key for key, value in LEAGUES.items()
                                       if value == event["_category"]),
                        "category": event["_category"],
                        "kickoff": kickoff.isoformat(),
                        "home": home["team"]["displayName"],
                        "away": away["team"]["displayName"],
                    })
                except (KeyError, IndexError, StopIteration, TypeError, ValueError):
                    continue

    fixtures.sort(key=lambda item: (item["kickoff"], item["category"], item["home"]))
    return fixtures


def _monitored_events(fixtures: list[dict], now: datetime) -> list[dict]:
    """Poll only scoreboard dates for fixtures whose scheduled check is due."""
    by_group: dict[tuple[str, str], list[dict]] = {}
    for fixture in fixtures:
        league = fixture.get("league") or next(
            (key for key, value in LEAGUES.items() if value == fixture.get("category")), "")
        if not league:
            continue
        try:
            kickoff = datetime.fromisoformat(fixture["kickoff"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError):
            continue
        day = kickoff.astimezone(timezone.utc).strftime("%Y%m%d")
        by_group.setdefault((league, day), []).append(fixture)

    selected = []
    now_ts = time.time()
    for (league, day), _items in by_group.items():
        # Multiple due matches in a league/date share one scoreboard response.
        ttl = 60
        cached = _monitored_cache.get((league, day))
        if not cached or now_ts - cached[0] >= ttl:
            fetched = _fetch(league, day)
            _monitored_cache[(league, day)] = (now_ts, fetched)
        else:
            fetched = cached[1]
        selected.extend(fetched)
    return selected


def fetch_recent_results(now: datetime | None = None,
                         fixtures: list[dict] | None = None) -> list[dict]:
    """Return every confirmed final from yesterday through tomorrow.

    The caller deduplicates and persists IDs, so this deliberately has no
    short "fresh result" window. ESPN marks live events as state=in and
    postponements/cancellations with non-final detail strings; neither passes.
    """
    now = now or datetime.now(timezone.utc)
    results = []
    events = _monitored_events(fixtures, now) if fixtures is not None else _all_events(now)
    for event in events:
        try:
            competition = event["competitions"][0]
            status = competition["status"]["type"]
            detail = (status.get("detail") or status.get("shortDetail") or "").lower()
            if (status.get("state") != "post" or not status.get("completed")
                    or any(word in detail for word in
                           ("postpon", "cancel", "abandon", "suspend", "delay"))):
                continue
            home, away = _sides(event)
            kickoff = datetime.fromisoformat(event["date"].replace("Z", "+00:00"))
            competitors = (home, away)
            scores = [int(float(team.get("score") or 0)) for team in competitors]
            teams = []
            for team, score in zip(competitors, scores):
                team_info = team.get("team", {})
                lines = team.get("linescores") or []
                half = None
                if len(lines) >= 2:
                    try:
                        half = int(float(lines[0].get("value", lines[0].get("displayValue"))))
                    except (TypeError, ValueError):
                        pass
                teams.append({
                    "name": team_info.get("displayName", "Unknown"),
                    "logo": team_info.get("logo", ""),
                    "score": score,
                    "halftime": half,
                    "shootout": team.get("shootoutScore") or team.get("penaltyKickScore"),
                })
            mode = "FT"
            if "pen" in detail:
                mode = "PEN"
            elif "aet" in detail or "extra time" in detail or "ot" in detail:
                mode = "AET"
            results.append({
                "id": str(event["id"]),
                "league": next((key for key, value in LEAGUES.items()
                                if value == event["_category"]), ""),
                "competition": event["_category"],
                "kickoff": kickoff.isoformat(),
                "home": teams[0],
                "away": teams[1],
                "status": mode,
                "status_detail": status.get("detail", "Final"),
                "scorers": [],
            })
        except (KeyError, IndexError, TypeError, ValueError, StopIteration):
            continue
    return results


def fetch_fixture_exceptions(now: datetime | None = None,
                             fixtures: list[dict] | None = None) -> dict[str, str]:
    """Return postponed, cancelled, or abandoned events without treating them as finals."""
    now = now or datetime.now(timezone.utc)
    exceptions = {}
    events = _monitored_events(fixtures, now) if fixtures is not None else _all_events(now)
    for event in events:
        try:
            status = event["competitions"][0]["status"]["type"]
            detail = (status.get("detail") or status.get("shortDetail") or "").strip()
            lowered = detail.lower()
            if "postpon" in lowered:
                exceptions[str(event["id"])] = f"postponed: {detail}"
            elif "abandon" in lowered:
                exceptions[str(event["id"])] = f"abandoned: {detail}"
            elif "cancel" in lowered:
                exceptions[str(event["id"])] = f"cancelled: {detail}"
        except (KeyError, IndexError, TypeError):
            continue
    return exceptions


def _sides(event: dict) -> tuple[dict, dict]:
    """(home, away) — ESPN does not guarantee the competitor order."""
    teams = event["competitions"][0]["competitors"]
    home  = next(t for t in teams if t["homeAway"] == "home")
    away  = next(t for t in teams if t["homeAway"] == "away")
    return home, away


def _story(event: dict, kind: str, age_hours: float) -> dict:
    category   = event["_category"]
    home, away = _sides(event)
    home_name  = home["team"]["displayName"]
    away_name  = away["team"]["displayName"]
    venue      = event["competitions"][0].get("venue", {}).get("fullName", "")
    where      = f" at {venue}" if venue else ""
    kickoff    = datetime.fromisoformat(event["date"])

    if kind == "result":
        home_goals, away_goals = int(home["score"]), int(away["score"])
        title = f"{home_name} {home['score']}-{away['score']} {away_name}"
        brief = f"Full time{where}. {category}."
        # 70 base + 5 a goal: a 4-3 thriller outranks a goalless draw
        score = 70 + 5 * (home_goals + away_goals)
        # Show whoever won. Picking off the headline alone gave the losing
        # side's celebration photo; a draw keeps the hosts.
        subject = away_name if away_goals > home_goals else home_name
    else:
        title   = f"{home_name} vs {away_name}"
        brief   = f"Kick-off {kickoff.strftime('%H:%M UTC')}{where}. {category}."
        score   = 55
        subject = home_name

    if category == "Champions League":
        score += 15

    return {
        "id":             f"{kind}-{event['id']}",
        "title":          title,
        "description":    brief,
        "link":           "",          # no article; skips the og:image lookup
        "source":         category,
        "category":       category,
        "published":      event["date"],
        "age_hours":      age_hours,
        "score":          score,
        "article_image":  "",          # see module docstring
        "image_subject":  subject,     # steers image_fetcher's team lookup
        "image_keywords": [f"{subject} football", f"{category} football",
                           "football match action"],
    }


def fetch_matches(now: datetime | None = None) -> list[dict]:
    """Return fresh completed results; upcoming fixtures use the daily roundup."""
    now            = now or datetime.now(timezone.utc)
    result_window  = float(os.getenv("RESULT_WINDOW_HOURS", "3"))

    stories = []
    for event in _all_events(now):
        try:
            status  = event["competitions"][0]["status"]["type"]
            kickoff = datetime.fromisoformat(event["date"])
        except (KeyError, IndexError, ValueError):
            continue

        # 'in' is a live match — never post a running score as full time
        if status["state"] == "post" and status.get("completed"):
            # ESPN dates the event by kick-off, so add a match's worth of time
            ended = kickoff + timedelta(minutes=115)
            age   = (now - ended).total_seconds() / 3600
            if 0 <= age <= result_window:
                stories.append(_story(event, "result", age))

    return stories


def _demo() -> None:
    """Windowing and status handling are the whole filter, so that is what
    gets checked — plus one live call to catch a payload shape change."""
    global _cache
    now = datetime(2026, 5, 24, 18, 0, tzinfo=timezone.utc)

    def event(hours_from_now: float, state: str, home="0", away="0", **extra):
        return {
            "id": f"e{hours_from_now}", "_category": extra.pop("cat", "Premier League"),
            "date": (now + timedelta(hours=hours_from_now)).isoformat(),
            "competitions": [{
                "status": {"type": {"state": state, "completed": state == "post"}},
                "venue": {"fullName": "Emirates Stadium"},
                "competitors": [
                    {"homeAway": "away", "score": away, "team": {"displayName": "Leeds United"}},
                    {"homeAway": "home", "score": home, "team": {"displayName": "Arsenal"}},
                ],
            }],
            **extra,
        }

    _cache = (time.time(), [
        event(1.0,  "pre"),                       # kicks off in an hour → post
        event(9.0,  "pre"),                       # tonight, too far out → skip
        event(-4,   "post", "3", "0"),            # finished 2h ago → post
        event(-30,  "post", "1", "1"),            # finished yesterday → skip
        event(-1,   "in",   "2", "0"),            # live right now → skip
    ])
    got = {s["id"]: s for s in fetch_matches(now)}

    assert set(got) == {"result-e-4"}, sorted(got)
    result = got["result-e-4"]

    # away listed first above, so this also proves homeAway beats list order
    assert result["title"] == "Arsenal 3-0 Leeds United", result["title"]
    assert result["score"] == 70 + 5 * 3, result["score"]
    # Champions League bonus (same id as result-e-4, so check it on its own)
    _cache = (time.time(), [event(-4, "post", "1", "1", cat="Champions League")])
    assert fetch_matches(now)[0]["score"] == 70 + 5 * 2 + 15

    # The image must show whoever won, not whoever the headline mentions first.
    for home, away, expect in (("3", "0", "Arsenal"),        # hosts win
                               ("0", "3", "Leeds United"),   # visitors win
                               ("1", "1", "Arsenal")):       # draw keeps hosts
        _cache = (time.time(), [event(-4, "post", home, away)])
        story = fetch_matches(now)[0]
        assert story["image_subject"] == expect, (home, away, story["image_subject"])

    # …and image_fetcher must actually honour that over the headline. Both
    # sides here are in its team map; unmapped clubs (Leeds above) just fall
    # through to the Pexels keywords, which is why this uses Chelsea.
    from src.image_fetcher import TEAM_FULL_NAMES, _earliest
    beaten = {"title": "Arsenal 0-3 Chelsea", "image_subject": "Chelsea"}
    assert _earliest(TEAM_FULL_NAMES, beaten["title"].lower()) == "arsenal"   # the loser
    assert _earliest(TEAM_FULL_NAMES, beaten["image_subject"].lower()) == "chelsea"

    # Live: proves the ESPN payload still has the keys _story() reaches into
    _cache = (0.0, [])
    events = _all_events(datetime.now(timezone.utc))
    for e in events[:5]:
        _story(e, "fixture", 0.0)
    print(f"OK — {len(events)} live events across {len(LEAGUES)} leagues, "
          f"{len(fetch_matches())} in window now")


if __name__ == "__main__":
    _demo()
