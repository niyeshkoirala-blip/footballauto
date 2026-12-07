"""Prepare and publish one football question each day at 05:00 Nepal time."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.graph_poster import post_comment, post_photo, post_reel
from src.image_creator import create_post_image, save_image
from src.reel_creator import classify_mood, create_reel, select_song

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATE_FILE = PROJECT_ROOT / "question_of_day.json"
LOCAL_TZ = ZoneInfo("Asia/Kathmandu")
BATCH_SIZE = 20
GENERATION_CANDIDATES = 25
QUESTION_TIME = (5, 0)
GENERIC_IMAGE_TERMS = ["football crowd in stadium", "football fans cheering"]
COPY_STOPWORDS = {
    "which", "what", "who", "when", "where", "why", "was", "were", "is", "are",
    "known", "called", "named", "the", "a", "an", "as", "of", "for", "in", "on",
    "to", "and", "or", "by", "with", "from", "did", "does", "has", "have", "had",
    "most", "many", "much", "football", "player", "team", "club", "legend",
}
CLUE_ALIASES = {
    "king": {"crown", "throne", "monarch", "royal", "royalty", "kingdom"},
    "brazilian": {"brazil", "samba", "selecao", "canarinho"},
}


def _empty_state() -> dict:
    return {
        "schema": 1, "bank": [], "next_index": 0,
        "seen": [], "used_fact_keys": [], "days": {},
    }


def _load_state() -> dict:
    if not STATE_FILE.exists():
        return _empty_state()
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read {STATE_FILE.name}; refusing to risk duplicate posts.") from exc
    if not isinstance(state, dict) or state.get("schema") != 1:
        raise RuntimeError(f"Unsupported {STATE_FILE.name} format; refusing to risk duplicate posts.")
    try:
        state.setdefault("bank", [])
        state.setdefault("next_index", 0)
        state.setdefault("seen", [])
        state.setdefault("used_fact_keys", [])
        state.setdefault("days", {})
        return state
    except (AttributeError, TypeError) as exc:
        raise RuntimeError(f"Invalid {STATE_FILE.name}; refusing to risk duplicate posts.") from exc


def _save_state(state: dict) -> None:
    state["days"] = dict(sorted(state["days"].items())[-45:])
    temp_file = STATE_FILE.with_suffix(".json.tmp")
    temp_file.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    temp_file.replace(STATE_FILE)


def _clean(value: object, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _json_object(raw: str) -> dict:
    """Parse model JSON with or without Markdown code fences."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
    match = re.search(r"\{[\s\S]*\}", raw)
    return json.loads(match.group(0) if match else raw)


def _key(question: str, fact_key: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", " ", (fact_key or question).lower()).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _groq_client():
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is required for the Question of the Day feature.")
    from groq import Groq
    return Groq(api_key=api_key)


def _generate_batch(seen: list[str], used_fact_keys: list[str]) -> list[dict]:
    """Generate twenty short, sourced facts with no exact or recent repeats."""
    client = _groq_client()
    avoid = "; ".join(used_fact_keys[-120:]) or "(none yet)"
    completion = client.chat.completions.create(
        model=os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
        messages=[
            {"role": "system", "content": (
                "Create accurate football history trivia. Return JSON only with the shape "
                '{"questions":[{"question":"...","answer":"...",'
                '"fact_key":"short unique entity and fact","source_url":"https://..."}]}.'
            )},
            {"role": "user", "content": (
                f"Generate exactly {GENERATION_CANDIDATES} concise, varied football-history questions. "
                "Cover players, international matches, clubs, competitions, records and legends. "
                "Each question should ask one clear fact, ideally under 18 words. Give its answer "
                "and a short fact_key useful for duplicate detection. Include a real, relevant "
                "reference URL from a reliable source such as FIFA, UEFA, a national federation, "
                "or Wikipedia. Do not put the answer in the question. Avoid repeating these "
                f"previous fact keys: {avoid}. Do not invent records or dates."
            )},
        ],
        max_tokens=5000,
        temperature=0.65,
    )
    raw = (completion.choices[0].message.content or "").strip()
    parsed = _json_object(raw)
    candidates = parsed.get("questions", []) if isinstance(parsed, dict) else []
    batch: list[dict] = []
    local_keys: set[str] = set()
    seen_set = set(seen)
    for item in candidates:
        if not isinstance(item, dict):
            continue
        question = _clean(item.get("question"), 180)
        answer = _clean(item.get("answer"), 100)
        fact_key = _clean(item.get("fact_key"), 100)
        source_url = _clean(item.get("source_url"), 500)
        if not question or not answer or not fact_key or not source_url.startswith("https://"):
            continue
        if not question.endswith(("?", "？")):
            question += "?"
        if answer.casefold() in question.casefold():
            continue
        fingerprint = _key(question, fact_key)
        if fingerprint in seen_set or fingerprint in local_keys:
            continue
        local_keys.add(fingerprint)
        batch.append({
            "question": question,
            "answer": answer,
            "fact_key": fact_key,
            "source_url": source_url,
            "fingerprint": fingerprint,
        })
        if len(batch) == BATCH_SIZE:
            break
    if len(batch) != BATCH_SIZE:
        raise RuntimeError(f"AI returned only {len(batch)} usable unique questions; need 20.")
    return batch


def _next_question(state: dict) -> dict:
    while state["next_index"] < len(state["bank"]):
        question = state["bank"][state["next_index"]]
        state["next_index"] += 1
        fingerprint = question.get("fingerprint") or _key(
            question.get("question", ""), question.get("fact_key", ""))
        if fingerprint in state["seen"]:
            continue
        question["fingerprint"] = fingerprint
        state["seen"].append(fingerprint)
        state["used_fact_keys"].append(question["fact_key"])
        return question

    state["bank"] = _generate_batch(state["seen"], state["used_fact_keys"])
    state["next_index"] = 0
    return _next_question(state)


def _write_copy() -> tuple[str, str]:
    """Write generic football-trivia copy without sending the question or answer."""
    fallback = (
        "One tiny football question. Absolutely no pressure—unless your group chat "
        "has already appointed you its unpaid stats department."
    )
    try:
        client = _groq_client()
        completion = client.chat.completions.create(
            model=os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
            messages=[
                {"role": "system", "content": (
                    "Write generic football-trivia copy. Do not mention any specific person, "
                    "country, team, nickname, title, era, record, number, or event. Add no "
                    "historical claims and do not hint at any answer."
                )},
                {"role": "user", "content": (
                    "Write one funny, mock-dramatic 1-2 sentence generic teaser for a football "
                    "trivia post, about fans showing off their trivia confidence. Do not mention "
                    "specific football facts or hint at an answer. Return only the teaser text."
                )},
            ],
            # The configured GPT OSS model uses part of this allowance for
            # reasoning before it emits the two short lines.
            max_tokens=1024,
            temperature=0.8,
        )
        caption = _clean(completion.choices[0].message.content, 500)
        if caption:
            brief = caption[:87].rsplit(" ", 1)[0].rstrip(" ,.;:")
            if len(caption) > 90:
                brief += "..."
            return caption, brief
    except Exception as exc:
        print(f"    [QOTD] Playful copy unavailable; using short fallback: {exc}")
        pass
    return fallback, "Your football trivia reputation is on the line."


def _record_for_today(state: dict, today: str) -> dict:
    record = state["days"].get(today)
    if record:
        return record
    question = _next_question(state)
    caption_copy, image_brief = _write_copy()
    if not _copy_is_safe(question["question"], question["answer"], caption_copy, image_brief):
        caption_copy = "One tiny trivia question. Your group chat's self-appointed professor is up next."
        image_brief = "Your trivia reputation is on the line."
    record = {
        "question": question,
        "caption_copy": caption_copy,
        "image_brief": image_brief,
        "photo_id": None,
        "photo_comment_done": False,
        "reel_id": None,
        "reel_comment_done": False,
    }
    state["days"][today] = record
    _save_state(state)
    return record


def _caption(record: dict) -> str:
    question = record["question"]
    # Keep answer last so it is revealed only after the question and playful copy.
    return (
        f"⚽ QUESTION OF THE DAY\n\n{question['question']}\n\n"
        f"{record['caption_copy']}\n\n"
        f"✅ Answer: {question['answer']}"
    )


def _copy_is_safe(question: str, answer: str, *copy_parts: str) -> bool:
    text = " ".join(copy_parts).casefold()
    words = set(re.findall(r"[a-z0-9]+", text))
    answer_words = set(re.findall(r"[a-z0-9]+", answer.casefold()))
    if answer.casefold() in text or answer_words & words:
        return False
    clues = set(re.findall(r"[a-z0-9]+", question.casefold())) - COPY_STOPWORDS
    if clues & words:
        return False
    return not any(CLUE_ALIASES.get(clue, set()) & words for clue in clues)


def _make_question_image(record: dict, pexels_api_key: str, page_name: str):
    question = record["question"]["question"]
    # Deliberately pass no answer, player name, team, badge, or story URL into
    # the visual pipeline. The image fetcher uses only generic football scenes.
    visual_story = {
        "id": f"question-{record['question']['fingerprint'][:16]}",
        "title": question,
        "description": "",
        "category": "Question of the Day",
        "source": "",
        "link": "",
        "article_image": "",
        "image_mode": "generic_football",
        "image_keywords": GENERIC_IMAGE_TERMS,
        "image_subject": "",
    }
    image = create_post_image(
        title=question,
        brief_text=record["image_brief"],
        category="Question of the Day",
        story=visual_story,
        pexels_api_key=pexels_api_key,
        page_name=page_name,
    )
    return image


def run_question_of_day(force: bool = False) -> bool:
    """Post today's QOTD, resuming any partial Meta run without duplicating it."""
    now = datetime.now(LOCAL_TZ)
    if not force and (now.hour, now.minute) < QUESTION_TIME:
        return False
    today = now.date().isoformat()
    state = _load_state()
    record = _record_for_today(state, today)
    if (record.get("photo_id") and record.get("photo_comment_done")
            and record.get("reel_id") and record.get("reel_comment_done")):
        return False

    pexels_api_key = os.getenv("PEXELS_API_KEY", "").strip()
    page_name = os.getenv("PAGE_NAME", "PITCH SIDE News")
    caption = _caption(record)
    question = record["question"]["question"]
    answer_comment = f"✅ Answer: {record['question']['answer']}"
    print(f"🧠  Question of the Day ({today} Nepal time): {question}")

    image = None
    if not record.get("photo_id") or not record.get("reel_id"):
        image = _make_question_image(record, pexels_api_key, page_name)
    if not record.get("photo_id"):
        photo_id = post_photo(caption, image)
        record["photo_id"] = photo_id
        _save_state(state)
    if not record.get("photo_comment_done"):
        post_comment(record["photo_id"], answer_comment)
        record["photo_comment_done"] = True
        _save_state(state)

    if not record.get("reel_id"):
        import tempfile

        image_path = Path(tempfile.gettempdir()) / f"qotd-{today}.jpg"
        reel_path = image_path.with_suffix(".mp4")
        try:
            save_image(image, image_path)
            mood = classify_mood(caption)
            song = select_song(mood)
            if not create_reel(image_path, reel_path, song):
                raise RuntimeError("Reel video generation failed")
            reel_id = post_reel(caption, str(reel_path))
            record["reel_id"] = reel_id
            _save_state(state)
        finally:
            image_path.unlink(missing_ok=True)
            reel_path.unlink(missing_ok=True)
    if not record.get("reel_comment_done"):
        post_comment(record["reel_id"], answer_comment)
        record["reel_comment_done"] = True
        _save_state(state)

    print("✅  Question of the Day photo, Reel, and answer comments published.")
    return True
