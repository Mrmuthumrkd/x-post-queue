#!/usr/bin/env python3
"""Scheduled X (Twitter) API v2 auto-poster with algorithm & cost guardrails.

Enforces 2026 X best practices before posting:
- Weighted 280-character limit check
- URL blocking by default (avoids organic reach drop and $0.20 vs $0.015 API fee)
- Hashtag cap (default max 1) and mention cap (default max 2)
- Duplicate post prevention (normalized SHA-256)
- Minimum spacing cooldown between posts (default 4 hours)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

X_TWEETS_URL = "https://api.x.com/2/tweets"
DEFAULT_QUEUE_PATH = Path(__file__).parent / "queue.json"

URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
HASHTAG_RE = re.compile(r"(?<![\w&])#[A-Za-z]\w*")
MENTION_RE = re.compile(r"(?<!\w)@[A-Za-z0-9_]{1,15}\b")

MAX_TWEET_WEIGHT = 280
URL_WEIGHT = 23


def normalize_text(text: str) -> str:
    """Collapse whitespace and lowercase for duplicate detection."""
    return " ".join(text.lower().split())


def content_hash(text: str) -> str:
    """Return SHA-256 hex digest of normalized tweet text."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def x_weighted_length(text: str) -> int:
    """Approximate X's weighted character count (URLs=23, wide/non-BMP=2, else=1)."""
    urls = URL_RE.findall(text)
    stripped = URL_RE.sub("", text)
    weight = len(urls) * URL_WEIGHT
    for ch in stripped:
        if ord(ch) > 0xFFFF or unicodedata.east_asian_width(ch) in ("W", "F"):
            weight += 2
        else:
            weight += 1
    return weight


def find_urls(text: str) -> list[str]:
    return URL_RE.findall(text)


def find_hashtags(text: str) -> list[str]:
    return HASHTAG_RE.findall(text)


def find_mentions(text: str) -> list[str]:
    return MENTION_RE.findall(text)


def parse_iso_utc(value: str) -> datetime:
    """Parse an ISO 8601 timestamp into a timezone-aware UTC datetime."""
    normalized = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def load_queue(queue_path: Path) -> list[dict[str, Any]]:
    if not queue_path.exists():
        raise FileNotFoundError(f"Queue file not found: {queue_path}")
    with queue_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise ValueError("queue.json must contain a JSON array of post objects.")
    return data


def save_queue(queue_path: Path, queue: list[dict[str, Any]]) -> None:
    """Atomically write queue.json so crashes never corrupt state."""
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=queue_path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(queue, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp_name, queue_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def validate_post(
    text: str,
    *,
    seen_hashes: set[str] | None = None,
    allow_urls: bool = False,
    max_hashtags: int = 1,
    max_mentions: int = 2,
) -> list[str]:
    """Return a list of validation error strings (empty if valid)."""
    errors: list[str] = []
    cleaned = (text or "").strip()
    if not cleaned:
        return ["Post text is empty."]

    weight = x_weighted_length(cleaned)
    if weight > MAX_TWEET_WEIGHT:
        errors.append(f"Weighted length {weight} exceeds X's {MAX_TWEET_WEIGHT}-char limit.")

    urls = find_urls(cleaned)
    if urls and not allow_urls:
        errors.append(
            f"Contains URL(s) {urls}. Blocked to protect reach and avoid X API's "
            "$0.20/post URL fee (vs $0.015/post). Pass --allow-urls or set ALLOW_URLS=true to override."
        )

    hashtags = find_hashtags(cleaned)
    if len(hashtags) > max_hashtags:
        errors.append(
            f"Found {len(hashtags)} hashtag(s) {hashtags}; max allowed is {max_hashtags} "
            "(3+ hashtags trigger spam filters on X)."
        )

    mentions = find_mentions(cleaned)
    if len(mentions) > max_mentions:
        errors.append(
            f"Found {len(mentions)} @mention(s) {mentions}; max allowed is {max_mentions} "
            "(avoid mass-tagging unrelated accounts)."
        )

    if seen_hashes is not None and content_hash(cleaned) in seen_hashes:
        errors.append("Duplicate post text detected.")

    return errors


def last_posted_time(queue: list[dict[str, Any]]) -> datetime | None:
    timestamps: list[datetime] = []
    for item in queue:
        if item.get("posted") and item.get("posted_at"):
            timestamps.append(parse_iso_utc(item["posted_at"]))
    return max(timestamps) if timestamps else None


def check_cooldown(
    queue: list[dict[str, Any]],
    min_gap_hours: float,
    now: datetime | None = None,
) -> tuple[bool, str | None]:
    """Return (allowed, message). Allowed is True if cooldown has elapsed."""
    if min_gap_hours <= 0:
        return True, None
    last_dt = last_posted_time(queue)
    if last_dt is None:
        return True, None
    current = now or datetime.now(timezone.utc)
    elapsed = current - last_dt
    required = timedelta(hours=min_gap_hours)
    if elapsed < required:
        remaining = required - elapsed
        mins = int(remaining.total_seconds() // 60)
        return (
            False,
            f"Cooldown active: last post was {elapsed.total_seconds() / 3600:.1f}h ago "
            f"(minimum gap: {min_gap_hours:g}h; ~{mins} min remaining).",
        )
    return True, None


def pick_next_post(
    queue: list[dict[str, Any]],
    now: datetime | None = None,
) -> tuple[int, dict[str, Any]] | None:
    """Return (index, entry) for the first unposted due item, or None."""
    current = now or datetime.now(timezone.utc)
    for idx, item in enumerate(queue):
        if item.get("posted"):
            continue
        scheduled_for = item.get("scheduled_for")
        if scheduled_for:
            due_dt = parse_iso_utc(scheduled_for)
            if due_dt > current:
                continue
        return idx, item
    return None


def posted_hashes(queue: list[dict[str, Any]], exclude_index: int | None = None) -> set[str]:
    hashes: set[str] = set()
    for idx, item in enumerate(queue):
        if idx == exclude_index:
            continue
        if item.get("posted") and item.get("text"):
            hashes.add(content_hash(item["text"]))
    return hashes


def load_env_file(env_path: Path) -> None:
    """Minimal .env loader (does not overwrite existing environment variables)."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def get_x_credentials() -> tuple[str, str, str, str]:
    required = [
        "X_API_KEY",
        "X_API_SECRET",
        "X_ACCESS_TOKEN",
        "X_ACCESS_TOKEN_SECRET",
    ]
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise RuntimeError(
            "Missing required X API environment variable(s): "
            + ", ".join(missing)
            + ". Set them in your shell, .env file, or GitHub Actions Secrets."
        )
    return (
        os.environ["X_API_KEY"],
        os.environ["X_API_SECRET"],
        os.environ["X_ACCESS_TOKEN"],
        os.environ["X_ACCESS_TOKEN_SECRET"],
    )


def post_to_x(text: str) -> str:
    """Publish a post via X API v2 (OAuth 1.0a User Context). Returns tweet ID."""
    import requests
    from requests_oauthlib import OAuth1

    api_key, api_secret, access_token, access_token_secret = get_x_credentials()
    auth = OAuth1(api_key, api_secret, access_token, access_token_secret)

    response = requests.post(
        X_TWEETS_URL,
        auth=auth,
        json={"text": text},
        timeout=30,
    )

    if response.status_code in (200, 201):
        payload = response.json()
        tweet_id = payload.get("data", {}).get("id")
        if not tweet_id:
            raise RuntimeError(f"Unexpected X API success response without tweet ID: {payload}")
        return str(tweet_id)

    hints = {
        401: "Check your X API keys and access tokens (invalid or revoked credentials).",
        402: "Check your X Developer Portal pay-per-use credit balance.",
        403: "Ensure your X app permissions are set to 'Read and write' and regenerate access tokens.",
        429: "Rate limit hit. Wait for the reset window before retrying.",
    }
    hint = hints.get(response.status_code, "")
    detail = response.text[:500]
    raise RuntimeError(
        f"X API returned HTTP {response.status_code}: {detail}" + (f" Hint: {hint}" if hint else "")
    )


def cmd_validate(queue: list[dict[str, Any]], args: argparse.Namespace) -> int:
    seen: set[str] = set()
    failures = 0
    for idx, item in enumerate(queue):
        item_id = item.get("id", f"index-{idx}")
        text = item.get("text", "")
        if item.get("posted"):
            seen.add(content_hash(text))
            continue
        errors = validate_post(
            text,
            seen_hashes=seen,
            allow_urls=args.allow_urls,
            max_hashtags=args.max_hashtags,
            max_mentions=args.max_mentions,
        )
        seen.add(content_hash(text))
        if errors:
            failures += 1
            print(f"[FAIL] {item_id}:")
            for err in errors:
                print(f"  - {err}")
        else:
            weight = x_weighted_length(text.strip())
            tags = len(find_hashtags(text))
            print(f"[OK]   {item_id} ({weight}/280 chars, {tags} hashtag)")

    if failures:
        print(f"\nValidation failed: {failures} post(s) have issues.")
        return 1
    print("\nAll queued unposted entries passed validation.")
    return 0


def cmd_status(queue: list[dict[str, Any]], args: argparse.Namespace) -> int:
    total = len(queue)
    posted_count = sum(1 for item in queue if item.get("posted"))
    pending_count = total - posted_count
    last_dt = last_posted_time(queue)
    print(f"Queue: {args.queue}")
    print(f"Total: {total} | Posted: {posted_count} | Pending: {pending_count}")
    if last_dt:
        print(f"Last posted (UTC): {last_dt.isoformat()}")
    else:
        print("Last posted (UTC): never")

    next_item = pick_next_post(queue)
    if next_item:
        _, entry = next_item
        preview = entry["text"].replace("\n", " / ")
        if len(preview) > 100:
            preview = preview[:97] + "..."
        print(f"Next due: {entry.get('id', '?')} [{entry.get('pillar', 'General')}] -> {preview}")
    else:
        print("Next due: none")
    return 0


def cmd_add(queue: list[dict[str, Any]], args: argparse.Namespace) -> int:
    text = args.add.strip()
    seen = {content_hash(item.get("text", "")) for item in queue if item.get("text")}
    errors = validate_post(
        text,
        seen_hashes=seen,
        allow_urls=args.allow_urls,
        max_hashtags=args.max_hashtags,
        max_mentions=args.max_mentions,
    )
    if errors:
        print("[FAIL] Cannot add post:")
        for err in errors:
            print(f"  - {err}")
        return 1

    next_num = len(queue) + 1
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    entry: dict[str, Any] = {
        "id": args.id or f"post-{today}-{next_num:03d}",
        "pillar": args.pillar,
        "text": text,
        "posted": False,
        "posted_at": None,
        "tweet_id": None,
    }
    if args.visual_idea:
        entry["visual_idea"] = args.visual_idea
    if args.reply_hint:
        entry["reply_hint"] = args.reply_hint
    queue.append(entry)
    save_queue(args.queue, queue)
    print(f"Added {entry['id']} ({x_weighted_length(text)}/280 chars) to {args.queue}")
    return 0


def cmd_post(queue: list[dict[str, Any]], args: argparse.Namespace) -> int:
    if not args.force:
        allowed, msg = check_cooldown(queue, args.min_gap_hours)
        if not allowed:
            print(msg)
            return 0

    next_item = pick_next_post(queue)
    if next_item is None:
        print("No due unposted entries left in queue.json. Add more drafts!")
        return 0

    idx, entry = next_item
    item_id = entry.get("id", f"index-{idx}")
    text = entry.get("text", "").strip()

    errors = validate_post(
        text,
        seen_hashes=posted_hashes(queue, exclude_index=idx),
        allow_urls=args.allow_urls,
        max_hashtags=args.max_hashtags,
        max_mentions=args.max_mentions,
    )
    if errors:
        print(f"[FAIL] Refusing to post {item_id}:")
        for err in errors:
            print(f"  - {err}")
        return 1

    weight = x_weighted_length(text)
    if args.dry_run:
        print(f"[DRY RUN] Would post {item_id} [{entry.get('pillar', 'General')}] ({weight}/280 chars):")
        print("---")
        print(text)
        print("---")
        if entry.get("visual_idea"):
            print(f"Visual idea: {entry['visual_idea']}")
        if entry.get("reply_hint"):
            print(f"Reply hint:  {entry['reply_hint']}")
        return 0

    tweet_id = post_to_x(text)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry["posted"] = True
    entry["posted_at"] = now_iso
    entry["tweet_id"] = tweet_id
    save_queue(args.queue, queue)
    print(f"Posted {item_id} successfully! tweet_id={tweet_id} posted_at={now_iso}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Auto-post queued X posts via X API v2.")
    parser.add_argument("--queue", type=Path, default=DEFAULT_QUEUE_PATH, help="Path to queue.json")
    parser.add_argument("--dry-run", action="store_true", help="Print next post without calling X API")
    parser.add_argument("--validate", action="store_true", help="Validate all unposted entries and exit")
    parser.add_argument("--status", action="store_true", help="Show queue summary and next due post")
    parser.add_argument("--add", type=str, help="Validate and append a new post to queue.json")
    parser.add_argument("--id", type=str, help="Optional ID when using --add")
    parser.add_argument("--pillar", type=str, default="General", help="Topic pillar when using --add")
    parser.add_argument("--visual-idea", type=str, help="Optional visual idea when using --add")
    parser.add_argument("--reply-hint", type=str, help="Optional reply hint when using --add")
    parser.add_argument("--force", action="store_true", help="Ignore spacing cooldown check")
    parser.add_argument(
        "--allow-urls",
        action="store_true",
        default=os.environ.get("ALLOW_URLS", "").lower() in ("1", "true", "yes"),
        help="Allow URLs in post body (note: X API v2 charges $0.20/post vs $0.015/post)",
    )
    parser.add_argument(
        "--max-hashtags",
        type=int,
        default=int(os.environ.get("MAX_HASHTAGS", "1")),
        help="Max hashtags allowed per post (default: 1)",
    )
    parser.add_argument(
        "--max-mentions",
        type=int,
        default=int(os.environ.get("MAX_MENTIONS", "2")),
        help="Max @mentions allowed per post (default: 2)",
    )
    parser.add_argument(
        "--min-gap-hours",
        type=float,
        default=float(os.environ.get("MIN_GAP_HOURS", "4")),
        help="Minimum hours between posts (default: 4)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_env_file(Path(__file__).parent / ".env")
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        queue = load_queue(args.queue)
        if args.validate:
            return cmd_validate(queue, args)
        if args.status:
            return cmd_status(queue, args)
        if args.add is not None:
            return cmd_add(queue, args)
        return cmd_post(queue, args)
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
