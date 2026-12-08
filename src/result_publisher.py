"""Durable, per-platform publisher for completed matches from fixture snapshots."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from src.graph_poster import (get_public_photo_url, post_result_facebook, post_result_instagram,
                              update_facebook_post_caption)
from src.image_creator import create_result_scorecard
from src.match_fetcher import fetch_fixture_exceptions, fetch_recent_results

ROOT = Path(__file__).resolve().parents[1]
STATE_FILE = ROOT / "match_results.json"
FIXTURE_FILE = ROOT / "daily_fixtures.json"
RETRY_MINUTES = (1, 5, 15, 60, 180)
RESULT_CHECK_DELAY_MINUTES = 3 * 60 + 15
RESULT_RETRY_MINUTES = 15
CORRECTION_CHECK_DELAY_HOURS = 24


def _load(path: Path, default: dict) -> dict:
    if not path.exists():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read {path.name}; refusing to risk duplicate match posts.") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"Invalid {path.name}; refusing to risk duplicate match posts.")
    return data


def _save(state: dict) -> None:
    temp = STATE_FILE.with_suffix(".json.tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(STATE_FILE)


def _caption(result: dict) -> str:
    home, away = result["home"], result["away"]
    score = f"{home['score']}–{away['score']}"
    if result.get("status") == "PEN":
        score += " (penalties)"
    lines = [
        f"🏁 {result['competition']} · {result.get('status', 'FT')}",
        f"{home['name']} {score} {away['name']}",
    ]
    if result.get("kickoff"):
        try:
            kickoff = datetime.fromisoformat(result["kickoff"].replace("Z", "+00:00"))
            lines.append(f"🕒 {kickoff.astimezone(ZoneInfo('Asia/Kathmandu')).strftime('%d %b %Y, %H:%M NPT')}")
        except (TypeError, ValueError):
            pass
    if home.get("halftime") is not None and away.get("halftime") is not None:
        lines.append(f"Half-time: {home['halftime']}–{away['halftime']}")
    if result.get("status") == "PEN" and home.get("shootout") is not None and away.get("shootout") is not None:
        lines.append(f"Penalty shoot-out: {home['shootout']}–{away['shootout']}")
    detail = result.get("match_details") or {}
    if detail.get("venue"):
        venue = detail["venue"]
        if detail.get("city"):
            venue += f", {detail['city']}"
        if detail.get("country"):
            venue += f", {detail['country']}"
        if detail.get("attendance"):
            venue += f" · Attendance {detail['attendance']:,}"
        lines.extend(["", f"📍 {venue}"])
    if detail.get("events"):
        lines.extend(["", "MATCH EVENTS"])
        lines.extend(f"{event['minute']} {event['text']}" for event in detail["events"])
    else:
        lines.extend(result.get("scorers") or [])
    if detail.get("team_stats"):
        home_stats = detail["team_stats"].get("home", [])
        away_stats = detail["team_stats"].get("away", [])
        pairs = []
        stat_labels = {
            "foulsCommitted": "Fouls", "yellowCards": "YC", "redCards": "RC",
            "offsides": "Offsides", "wonCorners": "Corners", "saves": "Saves",
            "possessionPct": "Poss", "totalShots": "Shots", "shotsOnTarget": "On target",
            "shotPct": "Shot %", "penaltyKickGoals": "Pens scored",
            "penaltyKickShots": "Pens taken", "accuratePasses": "Passes completed",
            "totalPasses": "Passes attempted", "passPct": "Pass %",
            "accurateCrosses": "Crosses completed", "totalCrosses": "Crosses attempted",
            "crossPct": "Cross %", "totalLongBalls": "Long balls",
            "accurateLongBalls": "Long balls completed", "longballPct": "Long ball %",
            "blockedShots": "Blocked shots", "effectiveTackles": "Tackles won",
            "totalTackles": "Tackles attempted", "tacklePct": "Tackle %",
            "interceptions": "Interceptions", "effectiveClearance": "Clearances",
            "totalClearance": "Total clearances",
        }
        away_by_name = {stat["name"]: stat for stat in away_stats}
        for home_stat in home_stats:
            away_stat = away_by_name.get(home_stat["name"])
            if not away_stat:
                continue
            name = home_stat["name"]
            label = stat_labels.get(name, home_stat["label"])
            values = []
            for stat in (home_stat, away_stat):
                value = stat["value"]
                raw = stat.get("raw")
                if name == "possessionPct":
                    value = f"{value}%"
                elif name.endswith("Pct") and raw is not None:
                    try:
                        pct = float(raw) * 100
                        value = f"{pct:g}%"
                    except (TypeError, ValueError):
                        pass
                values.append(value)
            pairs.append(f"{label} {values[0]}–{values[1]}")
        if pairs:
            lines.extend(["", f"TEAM STATS · {home['name']}–{away['name']}", " · ".join(pairs)])
    if detail.get("lineups"):
        lines.extend(["", "STARTING LINEUPS"])
        for side in ("home", "away"):
            lineup = detail["lineups"].get(side) or {}
            names = ", ".join(lineup.get("starters", []))
            if names:
                formation = f" ({lineup['formation']})" if lineup.get("formation") else ""
                lines.append(f"{lineup.get('team', '')}{formation}: {names}")
    if detail.get("player_leaders"):
        lines.extend(["", "PLAYER LEADERS"])
        for team in detail["player_leaders"]:
            entries = ", ".join(
                f"{leader['category']}: {leader['player']} ({leader['value']})"
                for leader in team.get("leaders", []))
            if entries:
                lines.append(f"{team['team']}: {entries}")
    if detail.get("broadcasts"):
        lines.append("Broadcast: " + ", ".join(detail["broadcasts"]))
    lines.extend(["", "Every match. Every result.", "#Football #FullTime #FootballResults"])
    return "\n".join(lines)


def _fingerprint(result: dict) -> str:
    return json.dumps({
        "home": result["home"], "away": result["away"],
        "status": result.get("status"), "scorers": result.get("scorers", []),
    }, sort_keys=True)


def _add_scorers(result: dict) -> bool:
    """Fetch the ESPN scoring summary when it exposes scorer names and minutes."""
    league = result.get("league")
    if not league:
        return False
    try:
        response = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/summary",
            params={"event": result["id"]}, timeout=15)
        response.raise_for_status()
        summary = response.json()
        scoring = summary.get("scoringPlays") or summary.get("keyEvents") or []
        using_key_events = not summary.get("scoringPlays") and bool(summary.get("keyEvents"))
        names = []
        events = []
        for play in scoring:
            play_type = play.get("type") or {}
            if isinstance(play_type, dict):
                play_type = play_type.get("text", play_type.get("type", ""))
            if using_key_events and not play.get("scoringPlay") \
                    and str(play_type).lower() not in {"goal", "penalty goal"}:
                continue
            participants = play.get("participants") or []
            people = [p.get("athlete", p) for p in participants if isinstance(p, dict)]
            athletes = play.get("athletesInvolved") or play.get("athletes") or []
            if not people and athletes:
                people = athletes
            scorer = (people[0].get("displayName", "") if people and isinstance(people[0], dict)
                      else play.get("shortText", "").removesuffix(" Goal"))
            clock = play.get("clock") or {}
            minute = clock.get("displayValue") if isinstance(clock, dict) else str(clock)
            if scorer:
                assist = people[1].get("displayName", "") if len(people) > 1 and isinstance(people[1], dict) else ""
                description = f"⚽ {scorer}{f' {minute}' if minute else ''}"
                if assist:
                    description += f" (assist: {assist})"
                team = play.get("team") or {}
                team_name = team.get("displayName", "") if isinstance(team, dict) else ""
                side = next((side for side in ("home", "away")
                             if team_name and team_name.casefold() ==
                             result.get(side, {}).get("name", "").casefold()), "")
                names.append({"text": description, "team": side or team_name})
        result["scorers"] = names[:12]

        key_events = summary.get("keyEvents") or []
        for event in key_events:
            event_type = (event.get("type") or {}).get("text", "")
            if event_type.lower() not in {
                    "goal", "penalty - scored", "yellow card", "red card", "substitution"}:
                continue
            minute = (event.get("clock") or {}).get("displayValue", "")
            participants = [p.get("athlete", {}) for p in event.get("participants", [])
                            if isinstance(p, dict)]
            names = [p.get("displayName", "") for p in participants if p.get("displayName")]
            team_name = (event.get("team") or {}).get("displayName", "")
            if event_type.lower() in {"goal", "penalty - scored"} and names:
                text = f"⚽ {names[0]}"
                if len(names) > 1:
                    text += f" (assist {names[1]})"
                if event.get("ownGoal"):
                    text += " (own goal)"
                elif event.get("penaltyKick") or event_type.lower() == "penalty - scored":
                    text += " (penalty)"
            elif event_type.lower() == "substitution":
                text = event.get("text") or event.get("shortText") or event_type
                text = text.replace("Substitution, ", "").replace(" replaces ", " for ").rstrip(".")
                text = f"🔁 {text}"
            elif event_type.lower() == "yellow card":
                text = f"🟨 {(event.get('text') or '').split(' is shown')[0]}"
            elif event_type.lower() == "red card":
                text = f"🟥 {(event.get('text') or '').split(' is shown')[0]}"
            else:
                text = event.get("text") or event.get("shortText") or event_type
            if not text.startswith(("⚽", "🔁", "🟨", "🟥")) and team_name:
                text = f"{team_name}: {text}"
            events.append({"minute": minute, "type": event_type, "text": text})

        venue = summary.get("gameInfo", {}).get("venue") or {}
        header_comp = (summary.get("header", {}).get("competitions") or [{}])[0]
        for side in ("home", "away"):
            if result.get(side, {}).get("halftime") is not None:
                continue
            participant = next((team for team in header_comp.get("competitors", [])
                                if team.get("homeAway") == side), {})
            linescores = participant.get("linescores") or []
            if len(linescores) >= 2:
                try:
                    result[side]["halftime"] = int(float(linescores[0].get("value", linescores[0].get("displayValue"))))
                except (TypeError, ValueError):
                    pass
        team_stats = {}
        for box_team in (summary.get("boxscore", {}).get("teams") or []):
            side = box_team.get("homeAway")
            team_stats[side] = [
                {"name": stat.get("name", ""), "label": stat.get("label", stat.get("name", "Stats")),
                 "value": stat.get("displayValue", ""), "raw": stat.get("displayValue", "")}
                for stat in box_team.get("statistics", [])
                if stat.get("displayValue") is not None
            ]
        lineups = {}
        for roster in (summary.get("rosters") or []):
            side = roster.get("homeAway")
            lineups[side] = {
                "team": (roster.get("team") or {}).get("displayName", ""),
                "formation": roster.get("formation", ""),
                "starters": [
                    (player.get("athlete") or {}).get("displayName", "")
                    for player in roster.get("roster", []) if player.get("starter")
                ],
            }
        player_leaders = []
        for team_group in (summary.get("leaders") or []):
            leaders = []
            for category in team_group.get("leaders", []):
                leader = next(iter(category.get("leaders", [])), {})
                athlete = leader.get("athlete") or {}
                if athlete.get("displayName"):
                    leaders.append({
                        "category": category.get("displayName", category.get("name", "Leader")),
                        "player": athlete["displayName"],
                        "value": leader.get("displayValue", ""),
                    })
            if leaders:
                player_leaders.append({
                    "team": (team_group.get("team") or {}).get("displayName", "Team"),
                    "leaders": leaders,
                })
        result["match_details"] = {
            "venue": venue.get("fullName", ""),
            "city": (venue.get("address") or {}).get("city", ""),
            "country": (venue.get("address") or {}).get("country", ""),
            "attendance": summary.get("gameInfo", {}).get("attendance"),
            "events": events,
            "team_stats": team_stats,
            "lineups": lineups,
            "player_leaders": player_leaders,
            "broadcasts": list(dict.fromkeys(
                broadcast.get("media", {}).get("shortName", "")
                for broadcast in (summary.get("broadcasts") or [])
                if broadcast.get("media", {}).get("shortName")
            )),
        }
        return True
    except Exception as exc:
        print(f"  [match results] Could not load scorer details for {result['id']}: {exc}")
        return False


def run_result_publisher(now: datetime | None = None) -> bool:
    """Wait 3h15 after kickoff, then check until final and retry each platform separately."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Result publisher requires a timezone-aware time.")
    state = _load(STATE_FILE, {"schema": 1, "matches": {}})
    if state.get("schema") != 1 or not isinstance(state.get("matches"), dict):
        raise RuntimeError("Invalid match_results.json; refusing to risk duplicate posts.")
    fixtures = _load(FIXTURE_FILE, {"schema": 1, "days": {}})
    changed = False

    # Keep the actual 07:30 fixture snapshot as the scope of result publishing.
    for day in fixtures.get("days", {}).values():
        for fixture in day.get("fixtures", []):
            event_id = str(fixture.get("id", ""))
            if not event_id:
                continue
            if event_id not in state["matches"]:
                state["matches"][event_id] = {
                    "fixture": fixture, "status": "monitoring",
                    "platforms": {"facebook": {}, "instagram": {}},
                    "created_at": now.isoformat(),
                }
                changed = True
            else:
                record = state["matches"][event_id]
                prior_fixture = record.get("fixture", {})
                if fixture.get("kickoff") != prior_fixture.get("kickoff"):
                    record["fixture"] = fixture
                    if str(record.get("status", "")).startswith(
                            ("postponed:", "cancelled:", "abandoned:")):
                        record["status"] = "monitoring"
                        record.pop("next_result_check_at", None)
                    changed = True

    due_fixtures: list[dict] = []
    due_ids: set[str] = set()
    for event_id, record in state["matches"].items():
        fixture = record.get("fixture")
        if not fixture or str(record.get("status", "")).startswith(
                ("postponed:", "cancelled:", "abandoned:")):
            continue
        if record.get("status") == "confirmed_final":
            final_seen = record.get("final_seen_at")
            if final_seen and not record.get("correction_checked_at"):
                try:
                    correction_due = (now - datetime.fromisoformat(final_seen)).total_seconds() \
                        >= CORRECTION_CHECK_DELAY_HOURS * 3600
                except ValueError:
                    correction_due = False
                if correction_due:
                    due_fixtures.append(fixture)
                    due_ids.add(event_id)
            continue

        try:
            kickoff = datetime.fromisoformat(fixture["kickoff"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError):
            continue
        if not record.get("next_result_check_at"):
            record["next_result_check_at"] = (
                kickoff.timestamp() + RESULT_CHECK_DELAY_MINUTES * 60)
            record["next_result_check_at"] = datetime.fromtimestamp(
                record["next_result_check_at"], tz=now.tzinfo).isoformat()
            changed = True
        try:
            is_due = now >= datetime.fromisoformat(record["next_result_check_at"])
        except ValueError:
            is_due = True
        if is_due:
            due_fixtures.append(fixture)
            due_ids.add(event_id)

    # Due fixtures in the same competition and UTC date share one scoreboard call.
    finals = {str(result["id"]): result for result in
              fetch_recent_results(now, due_fixtures)}
    exceptions = fetch_fixture_exceptions(now, due_fixtures)
    for event_id, record in state["matches"].items():
        if event_id in due_ids and event_id in exceptions and event_id not in finals:
            exception = exceptions[event_id]
            if record.get("status") != exception:
                record["status"] = exception
                record["status_updated_at"] = now.isoformat()
                print(f"  ℹ️  Match {event_id} is {exception}; no result post will be made.")
                changed = True
            continue
        if record.get("status") == "confirmed_final":
            result = record.get("result")
            if event_id in due_ids:
                corrected = finals.get(event_id)
                if corrected:
                    corrected["scorers"] = (record.get("result") or {}).get("scorers", [])
                    old_fingerprint = record.get("fingerprint")
                    new_fingerprint = _fingerprint(corrected)
                    if old_fingerprint and new_fingerprint != old_fingerprint:
                        record["corrected_at"] = now.isoformat()
                        record["correction"] = corrected
                        record["correction_note"] = (
                            "Provider changed final data. Facebook caption update is attempted; "
                            "the image and Instagram media remain to avoid a duplicate."
                        )
                        fb_post = record.get("platforms", {}).get("facebook", {}).get("post_id")
                        if fb_post:
                            try:
                                update_facebook_post_caption(
                                    fb_post, "⚠️ CORRECTED RESULT\n" + _caption(corrected))
                                record["platforms"]["facebook"]["correction_updated_at"] = now.isoformat()
                            except Exception as exc:
                                record["platforms"]["facebook"]["correction_error"] = str(exc)
                        record["result"] = corrected
                        record["fingerprint"] = new_fingerprint
                        result = corrected
                    record["correction_checked_at"] = now.isoformat()
                else:
                    # One correction check only; normal result posts do not poll forever.
                    record["correction_checked_at"] = now.isoformat()
                changed = True
        else:
            result = finals.get(event_id) if event_id in due_ids else None
            if event_id in due_ids and result is None:
                record["next_result_check_at"] = (
                    now.timestamp() + RESULT_RETRY_MINUTES * 60)
                record["next_result_check_at"] = datetime.fromtimestamp(
                    record["next_result_check_at"], tz=now.tzinfo).isoformat()
                changed = True
        if not result:
            continue
        old_result = record.get("result") or {}
        scorer_checked_at = record.get("scorers_checked_at")
        checked_recently = False
        if scorer_checked_at:
            try:
                checked_recently = (now - datetime.fromisoformat(scorer_checked_at)).total_seconds() < 86400
            except ValueError:
                pass
        if old_result.get("scorers"):
            result["scorers"] = old_result["scorers"]
        elif not checked_recently:
            retry_scorers_at = record.get("scorers_retry_at")
            scorer_retry_due = True
            if retry_scorers_at:
                try:
                    scorer_retry_due = now >= datetime.fromisoformat(retry_scorers_at)
                except ValueError:
                    pass
            if scorer_retry_due:
                if _add_scorers(result):
                    record["scorers_checked_at"] = now.isoformat()
                    record.pop("scorers_retry_at", None)
                else:
                    record["scorers_retry_at"] = (now.timestamp() + 900)
                    record["scorers_retry_at"] = datetime.fromtimestamp(
                        record["scorers_retry_at"], tz=now.tzinfo).isoformat()
        current_fingerprint = _fingerprint(result)
        previous_fingerprint = record.get("fingerprint")
        if previous_fingerprint and previous_fingerprint != current_fingerprint:
            record["corrected_at"] = now.isoformat()
            record["correction"] = result
            record["correction_note"] = (
                "Provider changed final data after publication. Facebook caption update is attempted; "
                "the published image and Instagram media are retained to avoid duplicate posts."
            )
            fb_post = record.get("platforms", {}).get("facebook", {}).get("post_id")
            if fb_post:
                try:
                    update_facebook_post_caption(
                        fb_post, "⚠️ CORRECTED RESULT\n" + _caption(result))
                    record["platforms"]["facebook"]["correction_updated_at"] = now.isoformat()
                except Exception as exc:
                    record["platforms"]["facebook"]["correction_error"] = str(exc)
                    print(f"  ⚠️  Could not update Facebook caption for corrected result {event_id}: {exc}")
            print(f"  ⚠️  Result corrected for {event_id}; existing post retained to prevent a duplicate.")
            changed = True
        record["result"] = result
        record["fingerprint"] = current_fingerprint
        record["status"] = "confirmed_final"
        record.setdefault("final_seen_at", now.isoformat())
        record.setdefault("correction_check_due_at", datetime.fromtimestamp(
            now.timestamp() + CORRECTION_CHECK_DELAY_HOURS * 3600,
            tz=now.tzinfo).isoformat())
        caption = _caption(result)
        image = None

        for platform in ("facebook", "instagram"):
            pub = record["platforms"].setdefault(platform, {})
            if pub.get("status") == "published":
                continue
            retry_at = pub.get("next_attempt_at")
            if retry_at:
                try:
                    if now < datetime.fromisoformat(retry_at):
                        continue
                except ValueError:
                    pass
            try:
                if platform == "facebook":
                    if image is None:
                        image = create_result_scorecard(result, os.getenv("PAGE_NAME", "PITCH SIDE NEWS"))
                    post_id, image_url, photo_id = post_result_facebook(caption, image)
                    pub.update({"status": "published", "post_id": post_id,
                                "photo_id": photo_id, "image_url": image_url,
                                "published_at": now.isoformat()})
                else:
                    facebook = record.get("platforms", {}).get("facebook", {})
                    image_url = facebook.get("image_url", "")
                    if not image_url and facebook.get("photo_id"):
                        image_url = get_public_photo_url(facebook["photo_id"])
                        if image_url:
                            facebook["image_url"] = image_url
                            _save(state)
                    if not image_url:
                        raise RuntimeError("Waiting for Facebook to provide the public scorecard image URL.")
                    post_id = post_result_instagram(caption, image_url)
                    pub.update({"status": "published", "post_id": post_id,
                                "published_at": now.isoformat()})
                pub.pop("last_error", None)
                pub.pop("next_attempt_at", None)
                print(f"  ✅ Result {event_id} published to {platform} ({pub['post_id']}).")
                _save(state)
            except Exception as exc:
                attempts = int(pub.get("attempts", 0)) + 1
                delay = RETRY_MINUTES[min(attempts - 1, len(RETRY_MINUTES) - 1)]
                pub.update({"status": "retry", "attempts": attempts,
                            "last_error": str(exc),
                            "next_attempt_at": (now.timestamp() + delay * 60)})
                # Store ISO timestamps so the durable JSON is easy to inspect.
                pub["next_attempt_at"] = datetime.fromtimestamp(
                    pub["next_attempt_at"], tz=now.tzinfo).isoformat()
                print(f"  ⚠️  {platform} result post {event_id} failed; retry in {delay} min: {exc}")
            changed = True
        if changed:
            record["updated_at"] = now.isoformat()
            _save(state)
    if changed:
        _save(state)
    return changed
