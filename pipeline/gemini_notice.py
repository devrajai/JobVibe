#!/usr/bin/env python3
"""Read government notice PDFs with Gemini and pull out the facts that matter.

Government recruitment is where JobVibe earns its keep, but the useful details
are locked inside a PDF: the closing date, the number of posts, the minimum
qualification. A student has to open a 12-page notice to find one line.

This module downloads each notice, extracts its text, and asks Gemini for a
small, fixed JSON: last date, vacancies, qualification, post name. The result is
merged into data/govt-live.json so the card can say "last date 20 Nov" instead
of "check the notice".

Safety rules:
  * only touches records whose url ends in .pdf and which are missing a date
  * every extraction is cached by URL, so a notice is read once, ever
  * capped per run (default 8) — PDFs are big and this is the expensive path
  * the date is only accepted if it parses as a real ISO date in the future
  * any failure is skipped; the listing keeps its existing text
"""
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOVT = ROOT / "data" / "govt-live.json"
CACHE = ROOT / "data" / "ai-cache.json"

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
MODELS = os.environ.get("GEMINI_MODELS", "gemini-2.5-flash,gemini-2.0-flash,gemini-1.5-flash").split(",")
MAX_PER_RUN = int(os.environ.get("NOTICE_MAX_PER_RUN", "8"))
UA = "JobVibeBot/1.0 (+https://github.com/devrajai/JobVibe)"

PROMPT = """This is text from an Indian government recruitment notice. Extract only what is stated.

Return ONLY minified JSON with exactly these keys:
{{"post":"<post name>","vacancies":<integer or 0>,"qualification":"<short>","last_date":"YYYY-MM-DD or null","apply_url":"<online application link or null>"}}

Rules:
- last_date is the closing date for applications. If the text gives only a walk-in interview date, use that.
- Never guess. If a field is not in the text, use null (or 0 for vacancies).
- Dates in Indian notices are often DD.MM.YYYY or DD/MM/YYYY; convert to YYYY-MM-DD.

Text:
{text}
"""


def get(url, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def pdf_text(raw, limit=6000):
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(io.BytesIO(raw))
        out = []
        for page in reader.pages[:6]:
            out.append(page.extract_text() or "")
            if sum(len(x) for x in out) > limit:
                break
        return re.sub(r"\s+", " ", " ".join(out))[:limit]
    except Exception:
        return ""


def call(key, prompt, model):
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 300,
                             "responseMimeType": "application/json"},
    }).encode()
    req = urllib.request.Request(API.format(model=model.strip(), key=key), data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.loads(r.read().decode("utf-8", "ignore"))
    if "candidates" not in data:
        raise RuntimeError((data.get("error") or {}).get("message", "no candidates"))
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


def good_date(s):
    if not s or not isinstance(s, str):
        return None
    try:
        d = datetime.strptime(s.strip()[:10], "%Y-%m-%d").date()
        return d.isoformat() if d >= date.today() else None
    except ValueError:
        return None


def main():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        print("GEMINI_API_KEY not set — skipping notice reading")
        return
    if not GOVT.exists():
        print("no government data file")
        return

    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    payload = json.loads(GOVT.read_text(encoding="utf-8"))
    done = fails = 0

    for job in payload.get("jobs", []):
        if done >= MAX_PER_RUN:
            break
        url = job.get("url") or ""
        if not url.lower().endswith(".pdf"):
            continue
        if job.get("last_date") and job.get("vacancies"):
            continue                              # already complete
        ck = "notice:" + hashlib.sha1(url.encode()).hexdigest()
        if ck in cache:
            facts = cache[ck]
        else:
            try:
                raw = get(url)
                text = pdf_text(raw)
                if len(text) < 200:
                    print(f"  ! {url[-40:]}: no readable text (scanned PDF?)")
                    continue
                facts, last = None, None
                for model in MODELS:
                    try:
                        facts = call(key, PROMPT.format(text=text), model)
                        break
                    except urllib.error.HTTPError as e:
                        last = e
                        if e.code == 429:
                            print("  rate limited — stopping")
                            CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
                            GOVT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
                            return
                        continue
                    except Exception as e:
                        last = e
                        continue
                if not facts:
                    fails += 1
                    print(f"  ! {url[-40:]}: {type(last).__name__ if last else 'no response'}")
                    if fails >= 3:
                        print("  three failures — stopping")
                        break
                    continue
                cache[ck] = facts
                time.sleep(1.2)
            except Exception as e:
                print(f"  ! {url[-40:]}: {type(e).__name__}")
                continue

        ld = good_date(facts.get("last_date"))
        if ld:
            job["last_date"] = ld
        try:
            v = int(facts.get("vacancies") or 0)
            if 0 < v < 100000:
                job["vacancies"] = v
        except (TypeError, ValueError):
            pass
        if facts.get("qualification"):
            job["qualification"] = str(facts["qualification"])[:80]
        done += 1

    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    GOVT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"notices: read {done} PDFs, cache holds {len(cache)} entries")


if __name__ == "__main__":
    main()
