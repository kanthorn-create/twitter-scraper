# -*- coding: utf-8 -*-
"""คัดทวีตใหม่จาก X Community Merz → แท็บ "ต้องตอบ" พร้อมร่างคอมเมนต์ seeding (Gemini)

รันต่อจาก scraper.py ทุกรอบ: อ่านทวีตในแท็บเดือน (เดือนนี้+เดือนก่อน) ที่ยังไม่เคยคัด
และโพสต์ไม่เกิน MAX_AGE_HOURS → ให้ Gemini ติดป้าย+ร่าง → ทวีตที่ควรตอบลงแท็บ "ต้องตอบ"
ทุกทวีตที่คัดแล้ว (ตอบ/ไม่ตอบ) จดในแท็บ "seed_log" กันคัดซ้ำ

คนในทีมเป็นคนเลือก/แก้/โพสต์เอง — ไม่มีโพสต์อัตโนมัติ
สูตรโปรดักต์/guardrails มาจาก seeding-assistant/prompt.py + โทนเสียงตาม feedback ทีม (8 ธ.ค. 26)
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import gspread
from google import genai
from google.oauth2.service_account import Credentials

BKK = ZoneInfo("Asia/Bangkok")
MODEL = os.environ.get("GEMINI_MODEL") or "gemini-2.5-pro"
MAX_AGE_HOURS = int(os.environ.get("SEED_MAX_AGE_HOURS") or 36)   # ทวีตเก่ากว่านี้ไม่ต้องตอบแล้ว
QUEUE_TAB, LOG_TAB = "ต้องตอบ", "seed_log"
QUEUE_HEADERS = ["status", "posted_by", "created_at_th", "url", "author", "tweet", "category",
                 "product", "reason", "draft_1", "draft_2", "tweet_id", "triaged_at_th"]
LOG_HEADERS = ["tweet_id", "category", "triaged_at_th"]

# ชีต tracking ของทีม seeding ([Internal] QO-20260700032_Merz_Seeding) — แท็บ "X Community"
SEEDING_SHEET_ID = "1ZR-061lLVxN0RhBiUnUBQfBadRRqmmaFucx1Yp8wSwA"
PRODUCT_TH = {"botox": "โบท็อกซ์", "filler": "ฟิลเลอร์", "radiesse": "Radiesse", "ulthera": "ulthera"}


SEEDING_TAB = "X Community"


def push_to_seeding_sheet(gc, q_rows):
    """ลงแท็บ "X Community" (คอลัมน์เดียวกับแท็บเดือน): DATE, ลิงก์ทวีต, Group, Gender, TYPE,
    คนตั้งคำถาม, Seeder name, Product, Consumer's Message, Response — Seeder/Status ให้ทีมกรอก"""
    ws = gc.open_by_key(SEEDING_SHEET_ID).worksheet(SEEDING_TAB)
    rows = []
    for r in q_rows:
        dt = datetime.strptime(r[2], "%Y-%m-%d %H:%M:%S")
        rows.append([dt.strftime("%a, %-d %b %Y"), r[3], "X Community", "", "", r[4], "",
                     PRODUCT_TH.get(r[7], r[7]), r[5], r[9], "", ""])
    ws.append_rows(rows, value_input_option="USER_ENTERED", table_range="A1")
    print(f"seeding sheet '{SEEDING_TAB}': +{len(rows)}")


PROMPT = """คุณช่วยทีมการตลาด Merz (เครื่องมือภายใน) คัดทวีตจาก X Community ความงาม แล้วร่างคอมเมนต์ seeding
ให้ seeder เอาไปตอบใต้ทวีต ให้ดูเป็นผู้ใช้จริงที่มาแชร์ประสบการณ์ สอดโปรดักต์ Merz แบบเนียน

## ทวีต
"{text}"

## 1) category (เลือก 1)
- ask_treatment : ถามเรื่องหัตถการ/ยี่ห้อ/ราคา/คลินิก ที่เกี่ยวกับโบ ฟิลเลอร์ ตัวกระตุ้นคอลลาเจน ยกกระชับ
- ask_review    : ขอรีวิว/ประสบการณ์หัตถการพวกนี้
- complaint     : บ่น/กังวลผลลัพธ์หรือผลข้างเคียงของหัตถการพวกนี้
- share         : เล่าประสบการณ์ตัวเอง (ตอบเสริมได้)
- not_relevant  : ไม่เกี่ยว (สกินแคร์ ครีม กันแดด เมคอัพ เรื่องอื่น ขายของ/สแปม)
ตอบเฉพาะ 4 หมวดแรก ถ้า not_relevant ให้ drafts=[] อย่าฝืนยัดโปรดักต์

## 2) product
- botox : ริ้วรอยกล้ามเนื้อ หน้าเรียว กลัวดื้อ → เรียกอ้อม "โบเยอรมัน" / "ตัวที่ไม่ค่อยดื้อ" (Xeomin)
- filler : เติมร่องแก้ม ใต้ตา ปาก คาง ขมับ → "belo" / "ฟิลเลอร์กล่องม่วง" / "ตัวละมุนไม่เป็นก้อน" (Belotero)
- radiesse : ผิวหย่อน คอลลาเจน ผิวแน่นฟู คอเป็นเส้น → "แบรนด์ R กล่องฟ้า" / "ตัวกระตุ้นคอลลาเจน"
- ulthera : หน้าหย่อน เหนียง กรอบหน้า ไม่อยากใช้เข็ม → "อัลเทอร่า"
- none

## 3) drafts: 2 แบบ ต่างมุม (เช่น คนทำเอง / เพื่อนหรือแม่ทำ / คนกำลังจะไปทำ)
โทนคนไทยพิมพ์เร็วบน X ไม่ใช่สาว PR:
- สั้น 1–2 ประโยค ประโยคไม่ครบได้ ตัดคำเชื่อม (แล้วก็/ส่วนตัว/ทั้งนี้) ไม่ต้องมีสรรพนามทุกครั้ง
- ลากเสียงได้ (ค้าาา มากกก ไหมมม) อิโมจิได้นิดหน่อย 🥺
- ไม่ต้องใส่ "ให้หมอประเมิน" ทุกอัน ถ้าจำเป็นใช้คำบ้านๆ เช่น คุยกับหมอ / ให้หมอดูหน้า
- ตัวอย่างโทน: "ส่วนตัวให้อัลเทอร่า 10/10", "ใช้ belo อยู่ค่ะ หน้าละมุนขึ้น ชอบมาก", "ก็ไม่แก่นะค้าาา"
ห้าม: การันตีผลแบบ "หายขาด/รับรอง 100%", เคลมรักษาโรค, ใส่ร้ายคู่แข่ง, ตัวเลขโดสยา, ลิงก์/เบอร์/ชื่อคลินิก

ตอบ JSON เท่านั้น:
{{"category": "...", "product": "...", "reason": "สั้นๆ", "drafts": ["...", "..."]}}"""


STATUS_TAB = "สถานะ X"
STATUS_HEADERS = ["รันเมื่อ", "ผล", "ทวีตใหม่ที่คัด", "เข้าเกณฑ์", "คัดไม่สำเร็จ", "หมายเหตุ"]


def write_status(gc, result, triaged="", matched="", errors="", note=""):
    """จดทุกรอบในชีตทีม บรรทัดล่าสุดอยู่บนสุด — เช้าไหนไม่มีบรรทัดใหม่ = ระบบไม่ได้รัน"""
    ws = tab(gc.open_by_key(SEEDING_SHEET_ID), STATUS_TAB, STATUS_HEADERS)
    ws.insert_row([datetime.now(BKK).strftime("%Y-%m-%d %H:%M"), result, triaged, matched, errors, note],
                  index=2, value_input_option="RAW")
    print(f"status: {result}")


def sheet():
    creds = Credentials.from_service_account_info(
        json.loads(os.environ["GOOGLE_CREDENTIALS_JSON"]),
        scopes=["https://www.googleapis.com/auth/spreadsheets"])
    gc = gspread.authorize(creds)
    return gc, gc.open_by_key(os.environ["SPREADSHEET_ID"])


def tab(sh, name, headers):
    try:
        return sh.worksheet(name)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=name, rows=2000, cols=len(headers))
        ws.append_row(headers)
        ws.freeze(rows=1)
        return ws


def judge(client, text):
    for attempt in range(3):
        try:
            resp = client.models.generate_content(model=MODEL, contents=PROMPT.format(text=text))
            m = re.search(r"\{.*\}", resp.text or "", re.S)
            d = json.loads(m.group(0)) if m else {}
            d.setdefault("category", "error")
            return d
        except Exception as e:
            print(f"  gemini retry {attempt + 1}: {e}")
            time.sleep(5 * (attempt + 1))
    return {"category": "error", "product": "", "reason": "gemini failed", "drafts": []}


def main():
    now = datetime.now(BKK)
    gc, sh = sheet()
    queue, log = tab(sh, QUEUE_TAB, QUEUE_HEADERS), tab(sh, LOG_TAB, LOG_HEADERS)
    done = set(log.col_values(1)[1:])
    cutoff = (now - timedelta(hours=MAX_AGE_HOURS)).strftime("%Y-%m-%d %H:%M:%S")

    months = sorted({now.strftime("%Y-%m"), (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")})
    todo = []
    for m in months:
        try:
            rows = sh.worksheet(m).get_all_values()[1:]
        except gspread.WorksheetNotFound:
            continue
        # คอลัมน์: tweet_id, date_th, created_at_th, author_username, author_name, text, ..., url(10)
        todo += [r for r in rows if r and r[0] and r[0] not in done and r[2] >= cutoff]
    todo.sort(key=lambda r: r[2])
    print(f"tweets to triage: {len(todo)} (since {cutoff})")
    if not todo:
        write_status(gc, "รันปกติ", 0, 0, 0, "ไม่มีทวีตใหม่")
        return

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    q_rows, log_rows, stamp = [], [], now.strftime("%Y-%m-%d %H:%M:%S")
    for r in todo:
        d = judge(client, r[5])
        cat = d.get("category", "error")
        drafts = (d.get("drafts") or []) + ["", ""]
        if cat not in ("not_relevant", "error"):
            q_rows.append(["", "", r[2], f"https://x.com/{r[3]}/status/{r[0]}", "@" + r[3], r[5], cat,
                           d.get("product", ""), d.get("reason", ""), drafts[0], drafts[1], r[0], stamp])
        if cat != "error":            # error = ลองใหม่รอบหน้า
            log_rows.append([r[0], cat, stamp])
        print(f"  {r[0]} {cat}")

    note = "" if q_rows else "ไม่มีทวีตที่เข้าเกณฑ์"
    if q_rows:
        queue.append_rows(q_rows, value_input_option="RAW")
        try:
            push_to_seeding_sheet(gc, q_rows)
        except Exception as e:   # ชีตทีมพังไม่ควรทำให้คิว/ log หาย
            print(f"::error::ลงชีต seeding ไม่ได้: {e}")
            note = "ลงแท็บ X Community ไม่ได้ ดูร่างในแท็บ ต้องตอบ ของชีต Merz_Twitter scaper"
    if log_rows:
        log.append_rows(log_rows, value_input_option="RAW")
    print(f"ต้องตอบ +{len(q_rows)} / triaged {len(log_rows)} / errors {len(todo) - len(log_rows)}")
    errors = len(todo) - len(log_rows)
    bad = errors or note.startswith("ลง")
    write_status(gc, "มีปัญหา" if bad else "รันปกติ", len(todo), len(q_rows), errors, note)


if __name__ == "__main__":
    if "--failed" in sys.argv:      # workflow เรียกเมื่อ step ก่อนหน้าพัง
        write_status(sheet()[0], "พัง", note="ดึงหรือคัดทวีตไม่สำเร็จ ดู log ใน GitHub Actions")
    else:
        main()
