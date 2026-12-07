#!/usr/bin/env python3
"""
Automatic Football Facebook Page Bot
─────────────────────────────────────
Fetches the latest football news, creates a branded post image,
and publishes it to a Facebook Page — all using free services.

Usage:
  python main.py --daemon         # 24/7: poll every POLL_SECONDS, post fresh news
  python main.py                  # one pass: post fresh eligible stories
  python main.py --dry-run        # fetch + score + create image; skip the upload
  python main.py --preview        # show next 15 stories; posts nothing
  python main.py --preview 30     # same but show next 30
  python main.py --preview --why  # also show which terms made each score
  python main.py --question-of-day # manually publish today's QOTD now
"""

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from src.news_fetcher      import (explain_story, fetch_news, same_event,
                                   score_story, is_priority_story)
from src.content_formatter import format_caption, format_image_brief
from src.image_creator     import create_post_image, save_image
from src.graph_poster      import post_photo, post_reel
from src.reel_creator      import create_reel, select_song
from src.fixture_schedule  import run_daily_fixture_schedule
from src.result_publisher  import run_result_publisher
from src.story_tracker     import (is_posted, mark_posted,
                                   telegram_was_notified,
                                   mark_telegram_notifications)
from src.question_of_day  import run_question_of_day
from src.telegram_notifier import is_configured as telegram_is_configured
from src.telegram_notifier import send_status_batch as telegram_send_status_batch

_STATE_COMMIT_LOCK = threading.Lock()


def _gather(max_stories: int, rejected: list[dict] | None = None) -> list[dict]:
    """RSS news; fixture roundups and final scores have their own publishers."""
    return fetch_news(max_stories=max_stories, rejected=rejected)


def _send_telegram_decisions(decisions: list[dict]) -> bool:
    """Send each decision once; rejected RSS rows are seen again every poll."""
    if not telegram_is_configured() or not decisions:
        return False
    pending = [d for d in decisions
               if not telegram_was_notified(d["notification_id"])]
    if not pending:
        return False
    sent = telegram_send_status_batch(pending)
    if sent:
        mark_telegram_notifications(list(sent))
    return bool(sent)


def _is_stale_rss_rejection(item: dict) -> bool:
    """Old archive entries are not new-post decisions; don't alert per item."""
    return item.get("reason", "").startswith("older than ")


def validate_config(dry_run: bool) -> None:
    # A normal post is always the first publishing action. Reel configuration
    required = ["PEXELS_API_KEY", "FB_PAGE_ID", "FB_PAGE_ACCESS_TOKEN"]
    if dry_run:
        required = ["PEXELS_API_KEY"]

    missing = [k for k in required if not os.getenv(k, "").strip()]
    if missing:
        print(f"\n❌  Missing environment variable(s): {', '.join(missing)}")
        print("    Copy .env.example → .env and fill in the values.\n")
        sys.exit(1)


def _publish(story: dict, dry_run: bool, pexels_api_key: str, page_name: str,
             dry_run_output_dir: Path | None = None) -> bool:
    """Create image and post (or save locally for dry-run). Returns True on success."""
    print(f"📰  {story['title'][:70]}")
    print(f"    Category : {story['category']}")
    print(f"    Score    : {story['score']}/100")
    print(f"    Source   : {story['source']}")

    caption    = format_caption(story)
    brief_text = format_image_brief(story)

    print("🎨  Creating image…")
    image = create_post_image(
        title          = story["title"],
        brief_text     = brief_text,
        category       = story["category"],
        story          = story,
        pexels_api_key = pexels_api_key,
        page_name      = page_name,
    )

    if dry_run:
        output_dir = dry_run_output_dir or Path.cwd()
        output_dir.mkdir(parents=True, exist_ok=True)
        image_path = output_dir / ("post.jpg" if dry_run_output_dir else "dry_run_output.jpg")
    else:
        image_path = Path(tempfile.gettempdir()) / f"football-{story['id']}.jpg"
    reel_path = (image_path.parent / "reel.mp4") if dry_run_output_dir else image_path.with_suffix(".mp4")
    try:
        save_image(image, image_path)
        if dry_run:
            print(f"    [DRY RUN] Image saved to {image_path} — skipping post upload.")
        else:
            print("[POST] Publishing normal post…")
            post_photo(caption, image)
            print("[POST] Published successfully")
            mark_posted(story["id"])

        _run_reel_pipeline(caption, image_path, reel_path, dry_run)
        return True
    except Exception as exc:
        print(f"[POST] Failed: {exc}")
        print("[REEL] SKIPPED — normal post was not published")
        return False
    finally:
        if not dry_run:
            for path in (image_path, reel_path):
                path.unlink(missing_ok=True)


def _run_reel_pipeline(caption: str, image_path: Path, reel_path: Path, dry_run: bool) -> None:
    """The second half of the pipeline; errors never undo a successful post."""
    print("[REEL] Starting Reel pipeline…")
    try:
        print("[REEL] Choosing a random song from the songs library…")
        song = select_song()
        print(f"[REEL] Song: {song.relative_to(Path.cwd()) if song.is_relative_to(Path.cwd()) else song}")
        print("[REEL] Creating 10-second video…")
        if not create_reel(image_path, reel_path, song):
            raise RuntimeError("video generation failed")
        if dry_run:
            print(f"[REEL] [DRY RUN] Video saved to {reel_path}; upload skipped")
            return
        print("[REEL] Publishing…")
        post_reel(caption, str(reel_path))
        print("[REEL] Reel published successfully")
    except Exception as exc:
        print(f"[REEL] Failed: {exc}")
        print("[PIPELINE] Post succeeded, Reel failed")


def _publication_order(stories: list[dict]) -> list[dict]:
    """Prioritize major clubs/nations, then freshness, then story score."""
    return sorted(stories, key=lambda s: (
        not is_priority_story(s), s["age_hours"], -s["score"],
    ))


def run(dry_run: bool = False) -> int:
    validate_config(dry_run)

    pexels_api_key    = os.getenv("PEXELS_API_KEY", "")
    page_name         = os.getenv("PAGE_NAME", "FOOTBALL NEWS")
    print("⚽  Football Page Bot starting… [post each fresh eligible story]\n")

    print("🔍  Fetching latest football news…")
    rejected_rss: list[dict] = []
    stories = _gather(200, rejected=rejected_rss)
    decisions = [
        {
            "notification_id": f"{item['id']}:rejected",
            "status": "rejected", "story": item, "reason": item["reason"],
        }
        for item in rejected_rss
        if not is_posted(item["id"])
        and not telegram_was_notified(f"{item['id']}:approved")
        and not _is_stale_rss_rejection(item)
    ]

    if not stories:
        if not dry_run and _send_telegram_decisions(decisions):
            _commit_state()
        print("    No stories found. Will retry next run.")
        return 0

    # Detect every valid fresh item. Score no longer decides whether a BBC
    # article is posted; it only breaks exact publication-time ties.
    new_stories = [s for s in stories if not is_posted(s["id"])]
    new_stories = _publication_order(new_stories)

    print(f"    Found {len(stories)} stories, {len(new_stories)} new.\n")
    priority_count = sum(1 for story in new_stories if is_priority_story(story))
    if priority_count:
        print(f"    ⚡ {priority_count} major-club/nation priority story(s) queued first.")

    if not new_stories:
        if not dry_run and _send_telegram_decisions(decisions):
            _commit_state()
        print("📭  No new stories to post.")
        return 0

    # BBC articles no longer need a high keyword score to post. Keep the
    # existing score gate for generated result cards, which are not
    # RSS articles, and drain larger backlogs over successive polls.
    shortlist = [
        story for story in new_stories
        if (not story["id"].startswith(("fixture-", "result-")) or story["score"] >= 50)
    ][:20]
    rejected_matches = [
        story for story in new_stories
        if story["id"].startswith(("fixture-", "result-")) and story["score"] < 50
    ]
    decisions.extend({
        "notification_id": f"{story['id']}:rejected",
        "status": "rejected", "story": story,
        "reason": "match card did not meet its score gate",
    } for story in rejected_matches)

    # Collapse retellings of one event. BBC lists some stories under two URLs,
    # so the id (a hash of the link) differs while the headline is identical —
    # that is what put the same match on the page more than once.
    deduped: list[dict] = []
    for s in shortlist:
        if any(same_event(s["title"], kept["title"]) for kept in deduped):
            mark_posted(s["id"], count=False)   # suppress without counting a post
            decisions.append({
                "notification_id": f"{s['id']}:rejected",
                "status": "rejected", "story": s,
                "reason": "duplicate coverage of an event already queued",
            })
            continue
        deduped.append(s)
    if len(deduped) < len(shortlist):
        print(f"    Collapsed {len(shortlist) - len(deduped)} duplicate retelling(s).")
    shortlist = deduped

    # Publish every remaining item immediately, newest first, without a delay.
    to_post = _publication_order(shortlist)
    print(f"    Queued {len(to_post)} story(s) to post.\n")
    decisions.extend({
        "notification_id": f"{story['id']}:approved",
        "status": "approved", "story": story,
        "reason": "passed the football, freshness, and duplicate filters",
    } for story in to_post)
    if not dry_run and _send_telegram_decisions(decisions):
        _commit_state()

    posted_count = 0
    for story in to_post:
        try:
            ok = _publish(story, dry_run, pexels_api_key, page_name)
            if ok:
                posted_count += 1
            elif not dry_run:
                if _send_telegram_decisions([{
                    "notification_id": f"{story['id']}:failed",
                    "status": "failed", "story": story,
                    "reason": "Facebook upload failed; see bot logs",
                }]):
                    _commit_state()
        except Exception as exc:
            print(f"❌  Error: {exc}\n")

    if posted_count == 0:
        print("\n📭  Nothing was posted this run.")
    else:
        print(f"\n🎉  Done — published {posted_count} post(s).")
    return posted_count


def _commit_state() -> None:
    """On GitHub Actions, push posted_stories.json after each post so state
    survives even if the long-running job is cancelled mid-flight."""
    if not os.getenv("GITHUB_ACTIONS"):
        return
    with _STATE_COMMIT_LOCK:
        os.system(  # ponytail: best-effort; workflow final commit is the backstop
            "git add posted_stories.json && "
            "if [ -f question_of_day.json ]; then git add question_of_day.json; fi && "
            "if [ -f daily_fixtures.json ]; then git add daily_fixtures.json; fi && "
            "if [ -f match_results.json ]; then git add match_results.json; fi && "
            'git -c user.name="github-actions[bot]" '
            '-c user.email="github-actions[bot]@users.noreply.github.com" '
            'commit -m "chore: update bot state [skip ci]" && '
            "git pull --rebase --autostash && git push"
        )


def _scheduled_posts_scheduler(stop_at: float, poll_seconds: int) -> None:
    """Check daily QOTD and fixture jobs independently from the news queue."""
    poll_seconds = max(1, poll_seconds)
    while time.time() < stop_at:
        try:
            if run_question_of_day():
                _commit_state()
        except Exception as exc:
            print(f"❌  Question of the Day error: {exc}")
        try:
            if run_daily_fixture_schedule():
                _commit_state()
        except Exception as exc:
            print(f"❌  Daily fixture schedule error: {exc}")
        try:
            if run_result_publisher():
                _commit_state()
        except Exception as exc:
            print(f"❌  Match result publisher error: {exc}")
        time.sleep(min(poll_seconds, max(1, stop_at - time.time())))


def daemon() -> None:
    """Listen continuously: poll the feeds every POLL_SECONDS, post fresh
    worthy news immediately. Exits after MAX_RUNTIME_MIN so the next
    scheduled GitHub Actions job can take over (24/7 via chained jobs)."""
    poll    = max(1, int(os.getenv("POLL_SECONDS", "30")))
    max_min = int(os.getenv("MAX_RUNTIME_MIN", "290"))
    start   = time.time()
    stop_at = start + max_min * 60

    threading.Thread(
        target=_scheduled_posts_scheduler,
        args=(stop_at, poll),
        name="daily-scheduled-posts",
        daemon=True,
    ).start()

    print(f"👂  Daemon mode: polling every {poll}s for {max_min} min "
          "(no daily post cap)\n")

    while time.time() < stop_at:
        try:
            if run() > 0:
                _commit_state()
        except Exception as exc:
            print(f"❌  Poll error: {exc}")
        time.sleep(poll)

    print("👋  Runtime limit reached — exiting so the next job takes over.")


def _why(story: dict) -> None:
    """Print which terms produced this story's score, title and description apart.

    ponytail: opt-in behind --why instead of always on. The breakdown is 1-6
    extra lines per story, which buries the ranked list it is meant to explain.
    """
    title, desc = story["title"], story.get("description", "")
    title_score = score_story(title)
    # The description's //3 lands on its sum, not per term, so take the discount
    # straight from score_story rather than restating the divisor here.
    desc_score  = score_story(title, desc) - title_score

    rows = explain_story(title, desc)
    for source, header in (("title", f"title {title_score:>4}"),
                           ("desc",  f"desc  {desc_score:>+4} (//3 of "
                                     f"{max(0, sum(p for p, _, _, s in rows if s == 'desc'))}"
                                     f"{', clamped' if sum(p for p, _, _, s in rows if s == 'desc') < 0 else ''})")):
        terms = [f"{t} {p:+}" + (f" “{ph}”" if ph and ph != t else "")
                 for p, ph, t, s in rows if s == source]
        if terms:
            print(f"       {header}  =  " + ",  ".join(terms))


def preview(count: int = 15, why: bool = False) -> None:
    """Show fresh eligible stories in publication order. No images or posts."""
    print("⚽  Football Page Bot — PREVIEW MODE  (all eligible fresh stories)\n")
    print("🔍  Fetching latest football news…")
    stories = _gather(100)

    if not stories:
        print("    No stories found.")
        return

    stories = _publication_order(stories)
    new_stories     = [s for s in stories if not is_posted(s["id"])]
    posted_stories  = [s for s in stories if     is_posted(s["id"])]

    print(f"    {len(stories)} stories fetched — "
          f"{len(new_stories)} new, {len(posted_stories)} already posted.\n")

    shown = new_stories[:count]
    sep   = "─" * 72

    print(sep)
    print(f"  NEXT {len(shown)} NEW STORIES  (newest first)\n")

    for i, story in enumerate(shown, 1):
        label     = ("⚡ PRIORITY — WOULD POST" if is_priority_story(story)
                     else "✅  WOULD POST")
        filled    = min(10, story["score"] // 10)   # bar caps at 10 blocks
        score_bar = "█" * filled + "░" * (10 - filled)

        print(f"  #{i:>2}  [{score_bar}] {story['score']:>4}  {label}")
        print(f"       {story['title']}")
        print(f"       {story['category']}  ·  {story['source']}")
        if why:
            _why(story)
        print()

    print(sep)
    print(f"  {len(new_stories)} new eligible stories would be posted.")
    if len(new_stories) > count:
        print(f"  Showing {count} of {len(new_stories)} — run  --preview {count + 15}  to see more.")
    print()


def telegram_dry_run() -> None:
    """Send labeled live-feed decisions to Telegram without posting or state writes."""
    if not telegram_is_configured():
        print("Telegram dry run needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env.")
        return

    rejected_rss: list[dict] = []
    stories = _gather(200, rejected=rejected_rss)
    decisions = [
        {
            "notification_id": f"{item['id']}:rejected",
            "status": "rejected", "story": item, "reason": item["reason"],
        }
        for item in rejected_rss
        if not is_posted(item["id"]) and not _is_stale_rss_rejection(item)
    ]
    new_stories = _publication_order(
        [story for story in stories if not is_posted(story["id"])]
    )
    shortlist = [
        story for story in new_stories
        if (not story["id"].startswith(("fixture-", "result-")) or story["score"] >= 50)
    ][:20]
    deduped = []
    for story in shortlist:
        if any(same_event(story["title"], prior["title"]) for prior in deduped):
            decisions.append({
                "notification_id": f"{story['id']}:rejected",
                "status": "rejected", "story": story,
                "reason": "duplicate coverage of an event already queued",
            })
        else:
            deduped.append(story)
    decisions.extend({
        "notification_id": f"{story['id']}:approved",
        "status": "approved", "story": story,
        "reason": "passed the football, freshness, and duplicate filters",
    } for story in deduped)

    approved = sum(item["status"] == "approved" for item in decisions)
    rejected = sum(item["status"] == "rejected" for item in decisions)
    print(f"Telegram dry run: {approved} would approve, {rejected} would reject.")
    sent = telegram_send_status_batch(decisions, dry_run=True)
    print(f"Telegram accepted {len(sent)} dry-run status item(s). No state was changed.")


if __name__ == "__main__":
    dry = "--dry-run" in sys.argv

    if "--daemon" in sys.argv:
        daemon()
    elif "--telegram-dry-run" in sys.argv:
        telegram_dry_run()
    elif "--question-of-day" in sys.argv:
        # Manual invocation posts today's QOTD immediately; the normal daemon
        # waits until 05:00 Asia/Kathmandu.
        if run_question_of_day(force=True):
            _commit_state()
    elif "--preview" in sys.argv:
        idx = sys.argv.index("--preview")
        try:
            count = int(sys.argv[idx + 1])
        except (IndexError, ValueError):
            count = 15
        preview(count, why="--why" in sys.argv)
    else:
        run(dry_run=dry)
