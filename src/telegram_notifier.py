"""Optional Telegram status notifications for RSS decisions."""

import os

import requests


def _credentials() -> tuple[str, str]:
    # Accept lowercase .env keys too; environment variable names are otherwise
    # case-sensitive on the bot's Linux runner.
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("telegram_bot_token") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or os.getenv("telegram_chat_id") or "").strip()
    return token, chat_id


def is_configured() -> bool:
    token, chat_id = _credentials()
    return bool(token and chat_id)


def send_status_batch(items: list[dict], dry_run: bool = False) -> set[str]:
    """Send a compact Telegram digest and return IDs included in sent chunks."""
    if not is_configured():
        return set()

    blocks = []
    for item in items:
        status = item["status"].lower()
        heading = ({
            "approved": "🧪 WOULD APPROVE (DRY RUN)",
            "rejected": "🧪 WOULD REJECT (DRY RUN)",
            "failed": "🧪 WOULD FLAG FACEBOOK FAILURE (DRY RUN)",
        } if dry_run else {
            "approved": "✅ APPROVED — queued for Facebook",
            "rejected": "❌ REJECTED",
            "failed": "⚠️ APPROVED — Facebook publish failed",
        }).get(status)
        if not heading:
            continue
        story = item.get("story", {})
        lines = [heading, story.get("title", "(untitled item)")[:220]]
        if item.get("reason"):
            lines.append(f"Reason: {item['reason'][:180]}")
        lines.append(f"Source: {story.get('source', 'BBC Sport')}")
        if story.get("link"):
            lines.append(story["link"][:800])
        blocks.append((item["notification_id"], "\n".join(lines)))

    chunks: list[list[tuple[str, str]]] = []
    current: list[tuple[str, str]] = []
    size = 0
    for block in blocks:
        extra = len(block[1]) + 2
        if current and size + extra > 3800:
            chunks.append(current)
            current, size = [], 0
        current.append(block)
        size += extra
    if current:
        chunks.append(current)

    token, chat_id = _credentials()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    sent: set[str] = set()
    for chunk in chunks:
        try:
            response = requests.post(
                url,
                json={
                    "chat_id": chat_id,
                "text": (
                    ("🧪 TELEGRAM DRY RUN — no Facebook posts will be made\n\n"
                     if dry_run else "")
                    + "\n\n──────────\n\n".join(text for _, text in chunk)
                ),
                    "disable_web_page_preview": True,
                },
                timeout=5,
            )
            if response.status_code >= 400 or not response.json().get("ok"):
                print(f"  [telegram] notification failed (HTTP {response.status_code})")
                continue
            sent.update(notification_id for notification_id, _ in chunk)
        except (requests.RequestException, ValueError) as exc:
            print(f"  [telegram] notification failed ({type(exc).__name__})")
    return sent
