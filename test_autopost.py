import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import autopost


class AutoPosterTests(unittest.TestCase):
    def test_validate_blocks_urls_by_default(self):
        errors = autopost.validate_post("Read more at https://example.com/guide")
        self.assertTrue(any("URL" in e for e in errors))

    def test_validate_allows_urls_when_enabled(self):
        errors = autopost.validate_post("Read more at https://example.com/guide", allow_urls=True)
        self.assertEqual(errors, [])

    def test_validate_hashtag_cap(self):
        ok = autopost.validate_post("Power density matters in AI racks. #GaN")
        self.assertEqual(ok, [])
        bad = autopost.validate_post("Too many tags #Web3 #Crypto #AI")
        self.assertTrue(any("hashtag" in e for e in bad))

    def test_validate_mention_cap(self):
        ok = autopost.validate_post("Comparing @ethereum and @solana throughput.")
        self.assertEqual(ok, [])
        bad = autopost.validate_post("Look @one @two @three please boost!")
        self.assertTrue(any("@mention" in e for e in bad))

    def test_validate_duplicate_detection(self):
        seen = {autopost.content_hash("Hello   World")}
        errors = autopost.validate_post("hello world", seen_hashes=seen)
        self.assertTrue(any("Duplicate" in e for e in errors))

    def test_validate_length_limit_and_emoji_weight(self):
        errors = autopost.validate_post("A" * 281)
        self.assertTrue(any("exceeds" in e for e in errors))
        # Emoji counts as 2 in weighted length
        self.assertEqual(autopost.x_weighted_length("Hi ⚡"), 5)

    def test_cooldown_blocks_recent_post(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        queue = [
            {"id": "1", "text": "Old post", "posted": True, "posted_at": (now - timedelta(hours=2)).isoformat()},
            {"id": "2", "text": "Next post", "posted": False},
        ]
        allowed, msg = autopost.check_cooldown(queue, min_gap_hours=4, now=now)
        self.assertFalse(allowed)
        self.assertIn("Cooldown active", msg)

        allowed_after, _ = autopost.check_cooldown(queue, min_gap_hours=1, now=now)
        self.assertTrue(allowed_after)

    def test_pick_next_skips_future_scheduled_entry(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        queue = [
            {"id": "future", "text": "Later", "posted": False, "scheduled_for": (now + timedelta(hours=5)).isoformat()},
            {"id": "now", "text": "Due now", "posted": False},
        ]
        idx, entry = autopost.pick_next_post(queue, now=now)
        self.assertEqual(idx, 1)
        self.assertEqual(entry["id"], "now")

    def test_post_flow_updates_queue_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            qpath = Path(tmp) / "queue.json"
            qpath.write_text(
                json.dumps([{"id": "p1", "pillar": "Test", "text": "Clean engineering insight.", "posted": False}]),
                encoding="utf-8",
            )
            with mock.patch("autopost.post_to_x", return_value="1234567890") as mocked:
                rc = autopost.main(["--queue", str(qpath)])
                self.assertEqual(rc, 0)
                mocked.assert_called_once_with("Clean engineering insight.")

            updated = json.loads(qpath.read_text(encoding="utf-8"))
            self.assertTrue(updated[0]["posted"])
            self.assertEqual(updated[0]["tweet_id"], "1234567890")
            self.assertIsNotNone(updated[0]["posted_at"])

    def test_seed_queue_passes_validation(self):
        seed_path = Path(__file__).parent / "queue.json"
        rc = autopost.main(["--queue", str(seed_path), "--validate"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
