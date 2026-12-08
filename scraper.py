import os
import sys
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from apify_client import ApifyClient
import gspread
from google.oauth2.service_account import Credentials

BKK = ZoneInfo("Asia/Bangkok")

APIFY_TOKEN = os.environ["APIFY_TOKEN"]
# xquik/x-community-scraper — ใช้ได้กับ Apify Free plan (actor เดิม 30kuelAvXhDxx4hB8 บล็อก free user ตั้งแต่ ธ.ค. 26)
ACTOR_ID = "xquik/x-community-scraper"
# ย้อนกี่วันต่อรอบ (กันซ้ำด้วย tweet_id อยู่แล้ว) — ตั้ง SINCE_DATE=YYYY-MM-DD เพื่อ backfill
LOOKBACK_DAYS = 1
COMMUNITY_ID = "1508883951074439169"

SPREADSHEET_ID = os.environ["SPREADSHEET_ID"]

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

HEADERS = [
    "tweet_id", "date_th", "created_at_th", "author_username", "author_name",
    "text", "retweet_count", "reply_count", "like_count", "quote_count",
    "url", "scraped_at_th",
]


def to_bangkok(twitter_time):
    """แปลงเวลา Twitter ('Mon Jun 01 18:33:00 +0000 2026') เป็นเวลาไทย.
    คืนค่า (date_th, datetime_th) เช่น ('2026-06-02', '2026-06-02 01:33:00')."""
    try:
        dt = datetime.strptime(twitter_time, "%a %b %d %H:%M:%S %z %Y")
        dt_th = dt.astimezone(BKK)
        return dt_th.strftime("%Y-%m-%d"), dt_th.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return "", twitter_time or ""


def run_actor():
    client = ApifyClient(APIFY_TOKEN)
    since = os.environ.get("SINCE_DATE") or (datetime.now(BKK) - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    max_items = int(os.environ.get("MAX_ITEMS") or 150)
    print(f"Actor {ACTOR_ID} since={since} maxItems={max_items}")
    run = client.actor(ACTOR_ID).call(run_input={
        "communityIds": [COMMUNITY_ID],
        "resources": ["tweets"],
        "includeDetails": False,
        "postsOrder": "Latest",
        "sinceDate": since,
        "maxItems": max_items,
    })
    items = list(client.dataset(run.default_dataset_id).iterate_items())
    print(f"Fetched {len(items)} tweets from Apify")
    if not items:
        # 0 ทวีต = มักเป็นปัญหาฝั่ง Apify (token/แพ็กเกจ/actor) ไม่ใช่ community เงียบ — ให้ workflow แดงเพื่อให้ GitHub ส่งอีเมลเตือน
        print(f"::error::Apify returned 0 tweets (run {run.id}) — check Apify plan/token/actor log")
        sys.exit(1)
    return items


def get_sheet(sheet_name):
    creds_json = os.environ["GOOGLE_CREDENTIALS_JSON"]
    creds_dict = json.loads(creds_json)
    creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
    gc = gspread.authorize(creds)
    sh = gc.open_by_key(SPREADSHEET_ID)
    try:
        ws = sh.worksheet(sheet_name)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=sheet_name, rows=5000, cols=len(HEADERS))
        ws.append_row(HEADERS)
    return ws


def get_existing_ids(ws):
    try:
        col = ws.col_values(1)[1:]  # skip header
        return set(col)
    except Exception:
        return set()


def tweet_to_row(tweet, scraped_at):
    tid = str(tweet.get("id", ""))
    date_th, created_at_th = to_bangkok(tweet.get("createdAt", ""))
    author = tweet.get("author") or {}
    return [
        tid,
        date_th,
        created_at_th,
        author.get("username") or author.get("userName", ""),
        author.get("name", ""),
        tweet.get("text", ""),
        tweet.get("retweetCount", 0),
        tweet.get("replyCount", 0),
        tweet.get("likeCount", 0),
        tweet.get("quoteCount", 0),
        f"https://twitter.com/i/web/status/{tid}",
        scraped_at,
    ]


def main():
    print("Starting scrape...")
    tweets = run_actor()

    now_th = datetime.now(BKK)
    scraped_at = now_th.strftime("%Y-%m-%d %H:%M:%S")

    # ลงแท็บตามเดือนของทวีต (date_th) — รอบ backfill ข้ามเดือนจะไม่ไปกองแท็บเดือนปัจจุบัน
    by_month = {}
    for tweet in tweets:
        row = tweet_to_row(tweet, scraped_at)
        if not row[0]:
            continue
        month = (row[1] or now_th.strftime("%Y-%m-%d"))[:7]
        by_month.setdefault(month, {})[row[0]] = row

    total = 0
    for month in sorted(by_month):
        ws = get_sheet(month)
        existing_ids = get_existing_ids(ws)
        new_rows = sorted((r for tid, r in by_month[month].items() if tid not in existing_ids), key=lambda r: r[2])
        if new_rows:
            ws.append_rows(new_rows, value_input_option="USER_ENTERED")
        print(f"{month}: +{len(new_rows)} new (of {len(by_month[month])})")
        total += len(new_rows)

    print(f"Added {total} new tweets" if total else "No new tweets to add")


if __name__ == "__main__":
    main()
