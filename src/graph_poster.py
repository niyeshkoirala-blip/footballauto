"""Publish Facebook Page photo posts and Reels through the Graph API.

Needs FB_PAGE_ID + FB_PAGE_ACCESS_TOKEN in .env; `python get_token.py` walks
you through getting a permanent page token with the right scopes.

Reels publishing is a three-phase upload:

  start   POST /{page_id}/video_reels  upload_phase=start
          → {"video_id": …, "upload_url": …}
  upload  POST {upload_url}  with the raw bytes, Authorization: OAuth <token>
  finish  POST /{page_id}/video_reels  upload_phase=finish&video_state=PUBLISHED

ponytail: single-chunk upload, no resume. Our reels are ~300 KB; add offset
chunking only if we ever post something big enough to fail mid-transfer.
"""

import os

import requests

GRAPH = "https://graph.facebook.com"


def _creds() -> tuple[str, str, str]:
    page_id = os.getenv("FB_PAGE_ID", "").strip()
    token   = os.getenv("FB_PAGE_ACCESS_TOKEN", "").strip()
    if not page_id or not token:
        raise RuntimeError(
            "FB_PAGE_ID / FB_PAGE_ACCESS_TOKEN not set — run `python get_token.py`."
        )
    return page_id, token, os.getenv("GRAPH_API_VERSION", "v27.0")


def _check(r: requests.Response, phase: str) -> dict:
    if r.status_code >= 400:
        # Graph puts the real reason in the body; the status alone is useless
        raise RuntimeError(f"reel {phase} failed {r.status_code}: {r.text[:200]}")
    return r.json()


def post_photo(caption: str, image) -> str:
    """Publish a PIL image as a Page photo post. Returns the post ID."""
    from io import BytesIO

    page_id, token, version = _creds()
    endpoint = f"{GRAPH}/{version}/{page_id}/photos"
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=90, optimize=True)
    result = _check(requests.post(
        endpoint,
        data={"caption": caption, "published": "true", "access_token": token},
        files={"source": ("football_news.jpg", buffer.getvalue(), "image/jpeg")},
        timeout=120,
    ), "photo")
    return result.get("post_id") or result["id"]


def get_public_photo_url(photo_id: str) -> str:
    """Resolve a Facebook photo node to the public CDN image URL Instagram can fetch."""
    page_id, token, version = _creds()
    photo = _check(requests.get(
        f"{GRAPH}/{version}/{photo_id}",
        params={"fields": "images", "access_token": token}, timeout=30,
    ), "result photo URL")
    images = photo.get("images") or []
    return images[0].get("source", "") if images else ""


def post_result_facebook(caption: str, image) -> tuple[str, str, str]:
    """Publish a result card and return (Page post ID, public image URL, photo ID)."""
    from io import BytesIO
    page_id, token, version = _creds()
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=90, optimize=True)
    result = _check(requests.post(
        f"{GRAPH}/{version}/{page_id}/photos",
        data={"caption": caption, "published": "true", "access_token": token},
        files={"source": ("match_result.jpg", buffer.getvalue(), "image/jpeg")},
        timeout=120,
    ), "result photo")
    photo_id = result["id"]
    post_id = result.get("post_id") or photo_id
    image_url = ""
    try:
        image_url = get_public_photo_url(photo_id)
    except Exception as exc:
        print(f"  [Instagram] Facebook post succeeded; could not fetch its image URL yet: {exc}")
    return str(post_id), image_url, str(photo_id)


def post_result_instagram(caption: str, image_url: str) -> str:
    """Publish a JPEG URL to the linked Instagram professional account."""
    ig_user_id = os.getenv("IG_USER_ID", "").strip()
    page_id, page_token, version = _creds()
    token = os.getenv("IG_ACCESS_TOKEN", "").strip() or page_token
    if not ig_user_id:
        page = _check(requests.get(
            f"{GRAPH}/{version}/{page_id}",
            params={"fields": "instagram_business_account", "access_token": page_token},
            timeout=30,
        ), "linked Instagram account lookup")
        ig_user_id = str((page.get("instagram_business_account") or {}).get("id", ""))
    if not ig_user_id:
        raise RuntimeError("No Instagram professional account is linked to this Facebook Page; set IG_USER_ID or link the account.")
    created = _check(requests.post(
        f"{GRAPH}/{version}/{ig_user_id}/media",
        data={"image_url": image_url, "caption": caption, "access_token": token},
        timeout=60,
    ), "Instagram media container")
    published = _check(requests.post(
        f"{GRAPH}/{version}/{ig_user_id}/media_publish",
        data={"creation_id": created["id"], "access_token": token},
        timeout=90,
    ), "Instagram result publish")
    return str(published["id"])


def update_facebook_post_caption(post_id: str, caption: str) -> None:
    """Update the text of an existing Page post after the provider corrects a result."""
    _, token, version = _creds()
    _check(requests.post(
        f"{GRAPH}/{version}/{post_id}",
        data={"message": caption, "access_token": token}, timeout=45,
    ), "corrected result caption")


def post_reel(caption: str, video_path: str) -> str:
    """Publish video_path as a Reel on the page. Returns the video id."""
    page_id, token, version = _creds()
    endpoint = f"{GRAPH}/{version}/{page_id}/video_reels"

    with open(video_path, "rb") as f:
        blob = f.read()

    started = _check(requests.post(
        endpoint,
        data={"upload_phase": "start", "access_token": token},
        timeout=60,
    ), "start")

    video_id   = started["video_id"]
    upload_url = started.get("upload_url") or \
        f"https://rupload.facebook.com/video-upload/{version}/{video_id}"

    print(f"    Uploading {len(blob) // 1024} KB to Facebook…")
    _check(requests.post(
        upload_url,
        headers={
            "Authorization": f"OAuth {token}",
            "offset":        "0",
            "file_size":     str(len(blob)),
        },
        data=blob,
        timeout=300,
    ), "upload")

    _check(requests.post(
        endpoint,
        data={
            "upload_phase": "finish",
            "video_id":     video_id,
            "video_state":  "PUBLISHED",
            "description":  caption,
            "access_token": token,
        },
        timeout=120,
    ), "finish")

    return video_id


def post_comment(object_id: str, message: str) -> str:
    """Publish a comment on a Page post or video/Reel. Needs pages_manage_engagement."""
    _, token, version = _creds()
    endpoint = f"{GRAPH}/{version}/{object_id}/comments"
    result = _check(requests.post(
        endpoint,
        data={"message": message, "access_token": token},
        timeout=60,
    ), "comment")
    return result["id"]


def _demo() -> None:
    """Checks the three phases are built correctly without a real token —
    the parts that silently break are the OAuth header (Graph rejects a plain
    Bearer) and posting the bytes as the body rather than a multipart file.
    """
    import json
    import tempfile
    from unittest.mock import patch

    os.environ["FB_PAGE_ID"]           = "12345"
    os.environ["FB_PAGE_ACCESS_TOKEN"] = "tok"
    calls = []

    class Fake:
        status_code = 200
        text = ""
        def json(self):
            return {"video_id": "vid1",
                    "upload_url": "https://rupload.facebook.com/video-upload/v27.0/vid1"}

    def fake_post(url, **kw):
        calls.append((url, kw))
        return Fake()

    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
        f.write(b"x" * 4096)
        path = f.name

    with patch("requests.post", fake_post):
        assert post_reel("caption here", path) == "vid1"

    assert len(calls) == 3, len(calls)
    start, upload, finish = calls

    assert start[0].endswith("/v27.0/12345/video_reels")
    assert start[1]["data"]["upload_phase"] == "start"

    # Graph rejects "Bearer"; the bytes must be the body, not files=
    assert upload[0].endswith("/video-upload/v27.0/vid1")
    assert upload[1]["headers"]["Authorization"] == "OAuth tok"
    assert upload[1]["headers"]["file_size"] == "4096"
    assert upload[1]["data"] == b"x" * 4096
    assert "files" not in upload[1]

    assert finish[1]["data"]["upload_phase"] == "finish"
    assert finish[1]["data"]["video_state"] == "PUBLISHED"
    assert finish[1]["data"]["description"] == "caption here"
    assert finish[1]["data"]["video_id"] == "vid1"

    # A Graph error must surface its body, not just the status code
    error_body = json.dumps({"error": {"message": "Invalid OAuth access token"}})

    class Err:
        status_code = 400
        text = error_body
        def json(self): return {}

    with patch("requests.post", lambda url, **kw: Err()):
        try:
            post_reel("c", path)
            raise AssertionError("should have raised")
        except RuntimeError as e:
            assert "Invalid OAuth" in str(e), e

    # Missing credentials must fail loudly, before any upload work
    os.environ["FB_PAGE_ID"] = ""
    try:
        post_reel("c", path)
        raise AssertionError("should have raised")
    except RuntimeError as e:
        assert "get_token.py" in str(e)

    os.unlink(path)
    print("OK")


if __name__ == "__main__":
    _demo()
