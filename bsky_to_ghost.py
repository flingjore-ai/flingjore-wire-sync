import os
import re
import json
import html
import time
import jwt
import requests
from pathlib import Path
from dotenv import load_dotenv
from urllib.parse import urlparse
from bs4 import BeautifulSoup
from datetime import datetime, timedelta, timezone
MAX_AGE_HOURS = int(os.getenv("MAX_AGE_HOURS", "24"))

load_dotenv()

GHOST_API_URL = os.getenv("GHOST_API_URL", "").rstrip("/")
GHOST_ADMIN_KEY = os.getenv("GHOST_ADMIN_KEY", "")
BSKY_HANDLE = os.getenv("BSKY_HANDLE", "flingjore.com")
DEFAULT_STATUS = os.getenv("GHOST_POST_STATUS", "published")

BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "seen_bsky_posts.json"
MAX_AGE_HOURS = int(os.getenv("MAX_AGE_HOURS", "24"))

BEAT_KEYWORDS = {
    "World": r"\b(putin|ukraine|russia|china|gaza|israel|iran|nato|g20|un|europe|eu|uk|britain|france|germany|middle east|taiwan|north korea|kremlin|beijing|kyiv)\b",
    "Politics": r"\b(trump|biden|white house|congress|senate|house|gop|democrat|republican|supreme court|doj|fbi|cia|pentagon|governor|election|vote|ballot|tariff|policy|bill|lawmaker)\b",
    "Tech": r"\b(ai|artificial intelligence|meta|google|apple|microsoft|openai|anthropic|cyber|hack|outage|quantum|crypto|software|chip|nvidia|semiconductor|algorithm|social media|faa)\b",
    "Business": r"\b(fed|federal reserve|inflation|market|stock|wall street|economy|economic|bank|jobs|recession|earnings|merger|ceo|oil|energy|retail|trade|gdp|interest rate)\b",
}


def load_seen() -> set:
    if STATE_FILE.exists():
        try:
            return set(json.loads(STATE_FILE.read_text(encoding="utf-8")))
        except Exception:
            return set()
    return set()


def save_seen(seen: set) -> None:
    STATE_FILE.write_text(json.dumps(sorted(seen), indent=2), encoding="utf-8")


def get_ghost_token(admin_key: str) -> str:
    key_id, secret = admin_key.split(":")
    iat = int(time.time())
    header = {"alg": "HS256", "typ": "JWT", "kid": key_id}
    payload = {"iat": iat, "exp": iat + 300, "aud": "/admin/"}
    token = jwt.encode(payload, bytes.fromhex(secret), algorithm="HS256", headers=header)
    return token if isinstance(token, str) else token.decode("utf-8")

def fetch_existing_ghost_posts(limit: int = 100) -> tuple[set[str], set[str]]:
    token = get_ghost_token(GHOST_ADMIN_KEY)
    endpoint = f"{GHOST_API_URL}/ghost/api/admin/posts/"
    headers = {"Authorization": f"Ghost {token}"}
    params = {"limit": limit, "formats": "html"}
    resp = requests.get(endpoint, headers=headers, params=params, timeout=15)
    resp.raise_for_status()

    existing_urls, existing_titles = set(), set()
    for p in resp.json().get("posts", []):
        if p.get("title"):
            existing_titles.add(p["title"].strip().lower())
        for u in re.findall(r"https://bsky\.app/profile/[^\"'<\s]+", p.get("html") or ""):
            existing_urls.add(u)
    return existing_urls, existing_titles

def fetch_bsky_feed(handle: str, limit: int = 15) -> list:
    url = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"
    params = {"actor": handle, "limit": limit, "filter": "posts_no_replies"}
    resp = requests.get(url, params=params, timeout=15)
    resp.raise_for_status()
    return resp.json().get("feed", [])


def detect_beats(text: str) -> list:
    tags = [{"name": "News Snaps"}]
    for beat, pattern in BEAT_KEYWORDS.items():
        if re.search(pattern, text, re.IGNORECASE):
            tags.append({"name": beat})
    return tags


def extract_primary_source(post: dict) -> tuple[str, str]:
    embed = post.get("embed") or {}
    if embed.get("$type") == "app.bsky.embed.external#view":
        ext = embed.get("external", {})
        if ext.get("uri"):
            return ext["uri"], ext.get("title", "").strip()

    for facet in post.get("record", {}).get("facets", []):
        for feat in facet.get("features", []):
            if feat.get("$type") == "app.bsky.richtext.facet#link" and feat.get("uri"):
                return feat["uri"], ""

    return "", ""


def extract_media(post: dict) -> tuple[str, str]:
    """Return (image_url, caption) for images, videos, link cards, or quote-posts."""
    from urllib.parse import urlparse

    embed = post.get("embed") or {}
    if embed.get("$type") == "app.bsky.embed.recordWithMedia#view":
        embed = embed.get("media") or {}

    etype = embed.get("$type", "")
    if etype == "app.bsky.embed.images#view":
        images = embed.get("images", [])
        if images:
            return images[0].get("fullsize", ""), images[0].get("alt", "").strip()
    elif etype == "app.bsky.embed.video#view":
        return embed.get("thumbnail", ""), embed.get("alt", "").strip()
    elif etype == "app.bsky.embed.external#view":
        ext = embed.get("external", {})
        thumb = ext.get("thumb", "")
        desc = ext.get("description", "").strip()
        uri = ext.get("uri", "")
        domain = urlparse(uri).netloc.removeprefix("www.") if uri else ""
        caption = desc[:160] if desc else (f"Source: {domain}" if domain else "")
        return thumb, caption
    return "", ""

def clean_body_text(text: str) -> str:
    text = re.sub(r"#gift(?:article)?\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?:https?://|www\.)\S+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?m)^\s*\d+\s*$", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def build_headline(text: str, ext_title: str) -> str:
    if ext_title:
        return ext_title[:120]
    first_sentence = re.split(r"(?<=[.!?])\s+", text.strip())[0]
    return first_sentence[:110].rstrip(" ,;:")

def fetch_existing_ghost_posts(limit: int = 100) -> tuple[set[str], set[str]]:
    token = get_ghost_token(GHOST_ADMIN_KEY)
    endpoint = f"{GHOST_API_URL.rstrip('/')}/ghost/api/admin/posts/"
    headers = {"Authorization": f"Ghost {token}"}
    params = {"limit": limit, "formats": "html"}
    resp = requests.get(endpoint, headers=headers, params=params, timeout=15)
    resp.raise_for_status()

    existing_urls, existing_titles = set(), set()
    for p in resp.json().get("posts", []):
        if p.get("title"):
            existing_titles.add(p["title"].strip().lower())
        for u in re.findall(r"https://bsky\.app/profile/[^\"'<\s]+", p.get("html") or ""):
            existing_urls.add(u)
    return existing_urls, existing_titles
    
def publish_to_ghost(post_data: dict) -> None:
    token = get_ghost_token(GHOST_ADMIN_KEY)
    endpoint = f"{GHOST_API_URL}/ghost/api/admin/posts/?source=html"
    headers = {
        "Authorization": f"Ghost {token}",
        "Content-Type": "application/json",
    }

    ghost_post = {
        "title": post_data["title"],
        "html": post_data["html"],
        "status": DEFAULT_STATUS,
        "tags": post_data["tags"],
    }
    if post_data.get("feature_image"):
        ghost_post["feature_image"] = post_data["feature_image"]
    if post_data.get("feature_image_caption"):
        cap = post_data["feature_image_caption"]
        ghost_post["feature_image_caption"] = html.escape(cap)
        ghost_post["feature_image_alt"] = cap[:125]

    if post_data.get("custom_excerpt"):
        ghost_post["custom_excerpt"] = post_data["custom_excerpt"]
    if post_data.get("published_at"):
        ghost_post["published_at"] = post_data["published_at"]

    resp = requests.post(endpoint, headers=headers, json={"posts": [ghost_post]}, timeout=15)
    resp.raise_for_status()

def get_photo_credit(article_url):
    """Scrape photo credit from the source article, falling back to publisher name."""
    domain = urlparse(article_url).netloc.replace("www.", "")
    default_credit = f"Image via {domain}"

    if not article_url:
        return default_credit

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
    }

    try:
        resp = requests.get(article_url, headers=headers, timeout=6)
        if resp.status_code != 200:
            return default_credit
        soup = BeautifulSoup(resp.text, "html.parser")
    except Exception:
        return default_credit

    og_site = soup.find("meta", property="og:site_name")
    if og_site and og_site.get("content"):
        default_credit = f"Image via {og_site['content'].strip()}"

    # 1. JSON-LD structured data
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict):
                    continue
                img = item.get("image") or item.get("primaryImageOfPage")
                if isinstance(img, list) and img:
                    img = img[0]
                if isinstance(img, dict):
                    credit = img.get("creditText") or img.get("copyrightNotice")
                    if credit and isinstance(credit, str):
                        return f"Photo: {credit.strip()}"
        except Exception:
            continue

    # 2. Explicit credit classes/tags
    credit_selectors = [
        "figure .credit",
        "figure .photo-credit",
        "figure .image-credit",
        "figure .caption-credit",
        "figcaption .credit",
        "figcaption cite",
        "[class*='photo-credit']",
        "[class*='image-credit']",
    ]
    for sel in credit_selectors:
        el = soup.select_one(sel)
        if el:
            text = re.sub(r"\s+", " ", el.get_text(strip=True))
            if 3 <= len(text) <= 120:
                return text

    # 3. Parenthetical or trailing credit inside <figcaption>
    figcaption = soup.find("figcaption")
    if figcaption:
        cap_text = re.sub(r"\s+", " ", figcaption.get_text(" ", strip=True))
        match = re.search(
            r"(\((?:AP|Reuters|Getty|AFP|Photo|Credit)[^)]+\)|(?:Photo|Image|Credit)\s*(?:by|:)\s*[^.]+)",
            cap_text,
            re.IGNORECASE,
        )
        if match:
            return match.group(0).strip("() ")

    return default_credit
    
def main():
    def main():
    if not GHOST_API_URL or ":" not in GHOST_ADMIN_KEY:
        raise ValueError("Check your .env file: GHOST_API_URL and GHOST_ADMIN_KEY are required.")

    seen = load_seen()
    existing_urls, existing_titles = fetch_existing_ghost_posts()
    feed = fetch_bsky_feed(BSKY_HANDLE)
    published_count = 0

    for item in reversed(feed):
        if item.get("reason", {}).get("$type") == "app.bsky.feed.defs#reasonRepost":
            continue

        post = item.get("post", {})
        uri = post.get("uri", "")
        if not uri or uri in seen:
            continue

        record = post.get("record", {})
        created_at = record.get("createdAt", "")
        published_at = None
        if created_at:
            try:
                post_dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
                if post_dt.tzinfo is None:
                    post_dt = post_dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - post_dt > timedelta(hours=MAX_AGE_HOURS):
                    seen.add(uri)
                    continue
                published_at = post_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            except ValueError:
                pass

        text = record.get("text", "").strip()
        if not text:
            continue

        text = clean_body_text(text)
        if not text:
            continue

        rkey = uri.split("/")[-1]
        bsky_url = f"https://bsky.app/profile/{BSKY_HANDLE}/post/{rkey}"
        primary_url, ext_title = extract_primary_source(post)
        feature_image, feature_caption = extract_media(post)
        title = build_headline(text, ext_title)

        if bsky_url in existing_urls or title.strip().lower() in existing_titles:
            seen.add(uri)
            continue

        tags = detect_beats(f"{title} {text}")

        body_html = f"<p>{html.escape(text).replace(chr(10), '<br>')}</p>"
        links = []
        if primary_url:
            links.append(f'<a href="{html.escape(primary_url)}" target="_blank" rel="noopener"><strong>Read the primary report &rarr;</strong></a>')
        links.append(f'<a href="{html.escape(bsky_url)}" target="_blank" rel="noopener">View original dispatch on Bluesky</a>')
        if feature_image and primary_url:
            feature_caption = get_photo_credit(primary_url)
        body_html += f'<p>{" &nbsp;|&nbsp; ".join(links)}</p>'

        try:
            publish_to_ghost({
                "title": title,
                "html": body_html,
                "tags": tags,
                "feature_image": feature_image,
                "feature_image_caption": feature_caption,
                "custom_excerpt": text[:300],
                "published_at": published_at,
            })
            seen.add(uri)
            existing_urls.add(bsky_url)
            existing_titles.add(title.strip().lower())
            published_count += 1
            tag_names = ", ".join(t["name"] for t in tags)
            print(f"Published: {title} [{tag_names}]")
        except Exception as e:
            print(f"Error publishing {uri}: {e}")

    save_seen(seen)
    print(f"Sync complete. {published_count} new post(s) published.")

if __name__ == "__main__":
    main()
