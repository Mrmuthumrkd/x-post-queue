# Free X Post Queue (GitHub + X — $0 / Month)

Grow your X account in **Web3 × Electrical/Electronics × Future Tech** without paying for the X API or risking account bans.

## Why Not a "Free Bot" Script?
- X discontinued its free API tier in Feb 2026 (direct API posts now cost `$0.015`/post, or `$0.20` with a URL).
- Unofficial cookie/browser automation bots violate X's rules and risk getting your account locked or banned (especially from GitHub Actions IPs).

## Your 100% Free Stack ($0 Forever)
1. **Free Daily Drafts (9:00 AM IST):** Already scheduled here — delivers 3 fresh, validated posts every morning.
2. **GitHub Pages One-Click Queue (`index.html`):** Opens your posts via X's official free composer link (`https://x.com/intent/post?text=...`).
3. **X's Built-In Scheduler (or Buffer Free):**
   - **X native scheduler** (`x.com`, iPhone, Android): Unlimited free single posts + images using the **calendar-clock icon**.
   - **Buffer Free**: Optional queue for up to **10 scheduled X posts** at a time (free slot opens each time one publishes).

## Set Up Free GitHub Pages (3 Minutes)
1. Create a **public** GitHub repo (e.g., `x-post-queue`) and push the files in `x-autoposter/`.
2. Open **Settings → Pages → Build and deployment**:
   - Source: **Deploy from a branch**
   - Branch: `main` / `/ (root)` → **Save**
3. Open `https://<your-username>.github.io/<repo-name>/` on your phone or laptop and bookmark it!
4. Each morning/week: tap **Open in X** → tap the **calendar-clock icon** to schedule at **10:00 AM**, **3:00 PM**, or **8:30 PM IST** → tap **Mark Done**.

Whenever you push updates to `queue.json`, GitHub Actions **automatically runs `test_autopost.py` and `autopost.py --validate`** for free to catch typos, >280-char posts, URLs, or hashtag spam.

## Local Preview (Optional)
```bash
python3 autopost.py --validate
python3 autopost.py --status
python3 -m http.server 8000  # open http://localhost:8000
```

## Optional Later: Paid X API v2 Auto-Posting
If you ever add pay-per-use credits in the X Developer Portal, [`.github/workflows/autopost.yml`](.github/workflows/autopost.yml) already has the commented-out cron schedule (`10:00 AM`, `3:00 PM`, `8:30 PM IST`). Just add the 4 secrets (`X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_TOKEN_SECRET`) and uncomment the `schedule:` block.
