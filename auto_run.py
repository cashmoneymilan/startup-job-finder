"""
Auto-run: Search for new jobs, deduplicate, email alerts, and redeploy.

Usage:
    python3 auto_run.py              # Run, email new jobs, redeploy
    python3 auto_run.py --dry-run    # Run but don't email or deploy
    python3 auto_run.py --no-deploy  # Email but skip Vercel deploy

Set up as a cron job:
    crontab -e
    0 8 * * 1,4  cd ~/startup-job-finder && python3 auto_run.py >> auto_run.log 2>&1

Environment:
    EXA_API_KEY       — required
    RESEND_API_KEY    — for email alerts (get free key at resend.com/signup)
    ALERT_EMAIL       — recipient (default: milanmuriithi@gmail.com)
"""

import os
import sys
import json
import subprocess
import time
import requests
from datetime import datetime
from startup_job_finder import QUERIES, EXCLUDE_DOMAINS, search_exa, deduplicate

ALERT_EMAIL = os.environ.get('ALERT_EMAIL', 'muriithi.studios@gmail.com')
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '')
DATA_FILE = os.path.join(os.path.dirname(__file__), 'public', 'data.json')
SEEN_FILE = os.path.join(os.path.dirname(__file__), 'seen_urls.json')
LOG_FILE = os.path.join(os.path.dirname(__file__), 'auto_run.log')


def load_seen():
    """Load set of previously seen URLs."""
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE) as f:
            return set(json.load(f))
    # Bootstrap from existing data.json
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE) as f:
            data = json.load(f)
        return {r.get('url', '').rstrip('/').lower() for r in data if r.get('url')}
    return set()


def save_seen(seen):
    with open(SEEN_FILE, 'w') as f:
        json.dump(sorted(seen), f)


def run_searches():
    """Run all queries and return raw results."""
    all_results = []
    queries = []
    for cat, qs in QUERIES.items():
        for q in qs:
            queries.append((cat, q))

    print(f"[{datetime.now().isoformat()}] Running {len(queries)} queries...")

    for i, (cat, query) in enumerate(queries):
        results = search_exa(query, num_results=10)
        for r in results:
            r['_category'] = cat
            r['_query'] = query
        all_results.extend(results)
        if i < len(queries) - 1:
            time.sleep(1)

    unique = deduplicate(all_results)
    # Filter Contra noise (freelancer profiles, not job listings)
    clean = []
    for r in unique:
        url = r.get('url', '')
        if 'contra.com' in url and ('/p/' in url or '/community/' in url or url.count('/') <= 3):
            continue
        clean.append(r)
    print(f"  Raw: {len(all_results)}, Unique: {len(unique)}, After Contra filter: {len(clean)}")
    return clean


def find_new_jobs(results, seen):
    """Return only jobs not in the seen set."""
    new = []
    for r in results:
        url = r.get('url', '').rstrip('/').lower()
        if url and url not in seen:
            new.append(r)
    return new


def send_email(new_jobs):
    """Send email alert with new jobs via Resend API."""
    if not RESEND_API_KEY:
        print("  RESEND_API_KEY not set — skipping email")
        return False

    if not new_jobs:
        print("  No new jobs to email")
        return True

    # Build HTML email
    cards = []
    for i, j in enumerate(new_jobs[:50]):
        title = j.get('title', 'Untitled')[:90]
        url = j.get('url', '')
        cat = j.get('_category', '').replace('_', ' ')
        summary = (j.get('summary', '') or '')[:220]
        try:
            domain = url.split('/')[2]
        except IndexError:
            domain = ''

        cat_colors = {
            'ops generalist': '#4ade80', 'growth': '#60a5fa', 'biz generalist': '#fbbf24',
            'product strategy': '#c084fc', 'interesting companies': '#f87171',
            'unconventional': '#fb923c', 'venture capital': '#2dd4bf',
            'creative ai consumer': '#f472b6', 'founder track': '#a78bfa',
        }
        tag_color = cat_colors.get(cat, '#a78bfa')

        cards.append(f"""
        <div style="background:#18181b;border:1px solid #27272a;border-radius:10px;padding:16px 18px;margin-bottom:10px">
          <div style="margin-bottom:12px">
            <span style="display:inline-block;background:{tag_color}22;color:{tag_color};font-size:11px;font-weight:600;padding:3px 10px;border-radius:4px;letter-spacing:0.3px">{cat}</span>
          </div>
          <a href="{url}" style="color:#fafafa;text-decoration:none;font-size:15px;font-weight:600;line-height:1.35;display:block;margin-bottom:6px">{title}</a>
          <div style="color:#52525b;font-size:12px;margin-bottom:10px">{domain}</div>
          <p style="color:#a1a1aa;font-size:13px;line-height:1.55;margin:0">{summary}</p>
          <div style="margin-top:12px">
            <a href="{url}" style="display:inline-block;background:#a78bfa;color:#09090b;font-size:12px;font-weight:600;padding:6px 16px;border-radius:6px;text-decoration:none">View Listing &rarr;</a>
          </div>
        </div>""")

    date_str = datetime.now().strftime('%B %d, %Y')
    html = f"""
    <!DOCTYPE html>
    <html><head><meta charset="utf-8"></head>
    <body style="margin:0;padding:0;background:#09090b;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Inter',sans-serif">
      <div style="max-width:560px;margin:0 auto;padding:32px 20px">

        <div style="text-align:center;margin-bottom:28px">
          <div style="display:inline-block;background:#a78bfa22;border-radius:50%;width:44px;height:44px;line-height:44px;text-align:center;font-size:20px;margin-bottom:12px">&#128270;</div>
          <h1 style="color:#fafafa;font-size:22px;font-weight:700;margin:0 0 4px;letter-spacing:-0.3px">{len(new_jobs)} New Job{'' if len(new_jobs)==1 else 's'} Found</h1>
          <p style="color:#52525b;font-size:13px;margin:0">Job Finder &middot; {date_str}</p>
        </div>

        {''.join(cards)}

        <div style="text-align:center;margin-top:24px;padding-top:20px;border-top:1px solid #1e1e22">
          <a href="https://startup-job-finder.vercel.app" style="display:inline-block;background:#27272a;color:#a1a1aa;font-size:13px;font-weight:500;padding:10px 24px;border-radius:8px;text-decoration:none;border:1px solid #3f3f46">Open Dashboard</a>
          <p style="color:#3f3f46;font-size:11px;margin-top:16px">Automated search via Exa API &middot; Runs Mon &amp; Thu</p>
        </div>

      </div>
    </body></html>
    """

    resp = requests.post('https://api.resend.com/emails', headers={
        'Authorization': f'Bearer {RESEND_API_KEY}',
        'Content-Type': 'application/json',
    }, json={
        'from': 'Job Finder <onboarding@resend.dev>',
        'to': [ALERT_EMAIL],
        'subject': f'{len(new_jobs)} new startup jobs found',
        'html': html,
    }, timeout=15)

    if resp.status_code == 200:
        print(f"  Email sent to {ALERT_EMAIL}")
        return True
    else:
        print(f"  Email failed: {resp.status_code} {resp.text[:200]}")
        return False


def update_data(results):
    """Merge new results into data.json."""
    existing = []
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE) as f:
            existing = json.load(f)

    # Merge: existing + new, deduped by URL
    seen_urls = set()
    merged = []
    for r in existing + results:
        url = r.get('url', '').rstrip('/').lower()
        if url and url not in seen_urls:
            seen_urls.add(url)
            merged.append(r)

    with open(DATA_FILE, 'w') as f:
        json.dump(merged, f, indent=2, default=str)

    print(f"  data.json: {len(existing)} -> {len(merged)} ({len(merged)-len(existing)} added)")
    return merged


def deploy():
    """Deploy to Vercel."""
    print("  Deploying to Vercel...")
    env = os.environ.copy()
    env['PATH'] = '/opt/homebrew/bin:/usr/local/bin:' + env.get('PATH', '')
    result = subprocess.run(
        ['vercel', 'deploy', '--prod', '--yes'],
        capture_output=True, text=True, timeout=60,
        cwd=os.path.dirname(__file__),
        env=env,
    )
    if result.returncode == 0:
        print("  Deployed successfully")
    else:
        print(f"  Deploy failed: {result.stderr[:200]}")


def main():
    dry_run = '--dry-run' in sys.argv
    no_deploy = '--no-deploy' in sys.argv

    print(f"\n{'='*60}")
    print(f"Auto-run: {datetime.now().isoformat()}")
    print(f"{'='*60}")

    # Load previously seen URLs
    seen = load_seen()
    print(f"Previously seen: {len(seen)} URLs")

    # Run searches
    results = run_searches()

    # Find new jobs
    new_jobs = find_new_jobs(results, seen)
    print(f"New jobs found: {len(new_jobs)}")

    if not new_jobs:
        print("No new jobs. Done.")
        return

    # Show new jobs
    for j in new_jobs[:10]:
        print(f"  + {j.get('title', 'Untitled')[:60]}")
    if len(new_jobs) > 10:
        print(f"  ... and {len(new_jobs)-10} more")

    if dry_run:
        print("\n[DRY RUN] Skipping email, save, and deploy")
        return

    # Update seen set
    for r in results:
        url = r.get('url', '').rstrip('/').lower()
        if url:
            seen.add(url)
    save_seen(seen)

    # Merge into data.json
    update_data(results)

    # Email alert
    send_email(new_jobs)

    # Deploy
    if not no_deploy:
        deploy()

    print(f"\nDone. {len(new_jobs)} new jobs processed.")


if __name__ == '__main__':
    main()
