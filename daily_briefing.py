import os
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from html import escape

import jwt
import requests

_raw_url = os.environ["GHOST_API_URL"].strip().rstrip("/")
GHOST_API_URL = _raw_url if _raw_url.startswith(("http://", "https://")) else f"https://{_raw_url}"
GHOST_ADMIN_KEY = os.environ["GHOST_ADMIN_KEY"]
SOURCE_TAG = os.getenv("BRIEFING_SOURCE_TAG", "news-snaps")
LOOKBACK_HOURS = int(os.getenv("BRIEFING_LOOKBACK_HOURS", "24"))

# Preferred display order for beats; any other tags appear alphabetically after these
BEAT_ORDER = [
    "Politics",
    "World",
    "National",
    "Business",
    "Tech",
    "Science",
    "Sports",
    "Culture",
]


def make_ghost_token() -> str:
    key_id, secret = GHOST_ADMIN_KEY.split(":")
    iat = int(time.time())
    header = {"alg": "HS256", "typ": "JWT", "kid": key_id}
    payload = {"iat": iat, "exp": iat + 300, "aud": "/admin/"}
    return jwt.encode(payload, bytes.fromhex(secret), algorithm="HS256", headers=header)


def ghost_headers() -> dict:
    return {
        "Authorization": f"Ghost {make_ghost_token()}",
        "Content-Type": "application/json",
    }


def fetch_recent_posts() -> list[dict]:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    filters = [f"status:published", f"published_at:>'{cutoff}'"]
    if SOURCE_TAG:
        filters.append(f"tag:{SOURCE_TAG}")

    params = {
        "filter": "+".join(filters),
        "include": "tags",
        "limit": "all",
        "order": "published_at desc",
        "formats": "html",
    }
    resp = requests.get(
        f"{GHOST_API_URL}/ghost/api/admin/posts/",
        headers=ghost_headers(),
        params=params,
        timeout=30,
    )
    resp.raise_for_status()
    posts = resp.json().get("posts", [])
    # Exclude any prior Daily Briefing posts
    return [
        p
        for p in posts
        if not any(t.get("slug") == "daily-briefing" for t in p.get("tags", []))
    ]


def pick_beat(post: dict) -> str:
    skip_slugs = {SOURCE_TAG, "daily-briefing"}
    for tag in post.get("tags", []):
        name = tag.get("name", "")
        slug = tag.get("slug", "")
        if not name or name.startswith("#") or slug in skip_slugs:
            continue
        return name
    return "Other"


def clean_snippet(post: dict) -> str:
    text = post.get("custom_excerpt") or post.get("excerpt") or ""
    if not text:
        raw_html = post.get("html") or ""
        text = re.sub(r"<[^>]+>", " ", raw_html)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 260:
        text = text[:257].rsplit(" ", 1)[0] + "..."
    return text


def build_briefing_html(posts: list[dict]) -> str:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for post in posts:
        grouped[pick_beat(post)].append(post)

    ordered_beats = [b for b in BEAT_ORDER if b in grouped]
    remaining = sorted(b for b in grouped if b not in BEAT_ORDER and b != "Other")
    if "Other" in grouped:
        remaining.append("Other")
    ordered_beats.extend(remaining)

    parts = [
        f"<p><em>Here is your morning roundup of the last {LOOKBACK_HOURS} hours of dispatches.</em></p>"
    ]

    for beat in ordered_beats:
        parts.append(f"<h2>{escape(beat)}</h2>")
        parts.append("<ul>")
        for post in grouped[beat]:
            title = escape(post.get("title", "Untitled"))
            url = escape(post.get("url", "#"))
            snippet = escape(clean_snippet(post))
            if snippet and snippet.lower() != title.lower():
                parts.append(f'<li><strong><a href="{url}">{title}</a></strong> — {snippet}</li>')
            else:
                parts.append(f'<li><strong><a href="{url}">{title}</a></strong></li>')
        parts.append("</ul>")

    return "\n".join(parts)


def create_draft(html: str, count: int) -> str:
    # Mountain Time date label (UTC-7 standard)
    mst_now = datetime.now(timezone.utc) - timedelta(hours=7)
    date_label = mst_now.strftime("%b %d, %Y")
    title = f"Daily Briefing: {date_label}"

    payload = {
        "posts": [
            {
                "title": title,
                "html": html,
                "status": "draft",
                "tags": [{"name": "Daily Briefing"}],
                "custom_excerpt": f"{count} dispatches from the last {LOOKBACK_HOURS} hours.",
            }
        ]
    }
    resp = requests.post(
        f"{GHOST_API_URL}/ghost/api/admin/posts/?source=html",
        headers=ghost_headers(),
        json=payload,
        timeout=30,
    )
    resp.raise_for_status()
    created = resp.json()["posts"][0]
    return created.get("id", "")


def main() -> None:
    posts = fetch_recent_posts()
    if not posts:
        print(f"No posts found in the last {LOOKBACK_HOURS} hours. Skipping draft.")
        return

    html = build_briefing_html(posts)
    draft_id = create_draft(html, len(posts))
    print(f"Created Daily Briefing draft ({draft_id}) with {len(posts)} posts.")


if __name__ == "__main__":
    main()
    def pick_feature_image(posts: list[dict]) -> tuple[str | None, str | None]:
    for post in posts:
        if post.get("feature_image"):
            return post["feature_image"], post.get("feature_image_alt") or post.get("title")
    fallback = os.getenv("BRIEFING_FEATURE_IMAGE", "").strip()
    return (fallback or None), None


def create_draft(html: str, count: int, feature_image: str | None = None, feature_image_alt: str | None = None) -> str:
    # Mountain Time date label (UTC-7 standard)
    mst_now = datetime.now(timezone.utc) - timedelta(hours=7)
    date_label = mst_now.strftime("%b %d, %Y")
    title = f"Daily Briefing: {date_label}"

    post_data = {
        "title": title,
        "html": html,
        "status": "draft",
        "tags": [{"name": "Daily Briefing"}],
        "custom_excerpt": f"{count} dispatches from the last {LOOKBACK_HOURS} hours.",
    }
    if feature_image:
        post_data["feature_image"] = feature_image
    if feature_image_alt:
        post_data["feature_image_alt"] = feature_image_alt

    resp = requests.post(
        f"{GHOST_API_URL}/ghost/api/admin/posts/?source=html",
        headers=ghost_headers(),
        json={"posts": [post_data]},
        timeout=30,
    )
    resp.raise_for_status()
    created = resp.json()["posts"][0]
    return created.get("id", "")


def main() -> None:
    posts = fetch_recent_posts()
    if not posts:
        print(f"No posts found in the last {LOOKBACK_HOURS} hours. Skipping draft.")
        return

    html = build_briefing_html(posts)
    feature_image, feature_image_alt = pick_feature_image(posts)
    draft_id = create_draft(html, len(posts), feature_image, feature_image_alt)
    print(f"Created Daily Briefing draft ({draft_id}) with {len(posts)} posts.")


if __name__ == "__main__":
    main()
