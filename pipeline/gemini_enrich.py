#!/usr/bin/env python3
"""Gemini enrichment for JobVibe listings.

The key lives only in GitHub Secrets (GEMINI_API_KEY) and is read here from the
environment. It is never written to a file, never inlined into index.html and
never sent to the browser — the site stays a static page.

What this adds to every new listing:
  * cat   — the right field/course, chosen from the site's own categories
  * el    — minimum education (10 / 12 / iti / dip / grad / pg / any)
  * sk    — 2-3 skill tags taken from the actual text, not the title
  * ai    — one plain sentence a student can read in two seconds
  * scam  — a flag; flagged listings are dropped before they reach the site

Cost discipline — this is what keeps it free-tier-safe now and cheap later:
  * a cache keyed by title+employer means each job is sent to Gemini exactly
    once, ever; re-running costs nothing for jobs already done
  * GEMINI_MAX_PER_RUN caps work per run (default 40)
  * on 429 it backs off and stops cleanly rather than burning the quota
  * if the key is missing or rejected, it exits 0 and the site still builds —
    enrichment is an upgrade, never a dependency

Run:  python3 pipeline/gemini_enrich.py && python3 build.py
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIVE = ROOT / "data" / "live.json"
GOVT = ROOT / "data" / "govt-live.json"
CACHE = ROOT / "data" / "ai-cache.json"
COURSEMAP = ROOT / "data" / "course-map.json"

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
MODELS = os.environ.get("GEMINI_MODELS", "gemini-2.5-flash,gemini-2.0-flash,gemini-1.5-flash").split(",")
MAX_PER_RUN = int(os.environ.get("GEMINI_MAX_PER_RUN", "40"))
SLEEP = float(os.environ.get("GEMINI_SLEEP", "1.2"))

EDU = ("10", "12", "iti", "dip", "grad", "pg", "any")


def categories():
    try:
        cm = json.loads(COURSEMAP.read_text(encoding="utf-8"))
        return sorted({c["category"] for c in cm.get("courses", [])})
    except Exception:
        return ["Pharmacy", "Nursing", "Paramedical", "Medical", "IT & Data", "Engineering"]


CATS = categories()

PROMPT = """You are tagging a job advert for an Indian job portal used by students and freshers.

Return ONLY minified JSON, no markdown, with exactly these keys:
{{"cat":"<category>","el":"<10|12|iti|dip|grad|pg|any>","sk":["..","..",".."],"ai":"<one sentence, max 20 words>","scam":true|false}}

Categories (choose exactly one): {cats}

Rules:
- el is the MINIMUM education needed. "any" means no degree required.
- sk: 2-3 short skills or requirements actually implied by the text; if thin, use the title.
- ai: what the person would actually do, in plain English a 19-year-old understands. No marketing words.
- scam: true ONLY if the advert asks the candidate for money (registration/security/training fee),
  promises a guaranteed job, or names no verifiable employer. Otherwise false.

Job title: {title}
Employer: {org}
Location: {city}
Text: {text}
"""


def key_of(job):
    raw = f"{job.get('t','')}|{job.get('o','')}".lower().strip()
    return hashlib.sha1(raw.encode()).hexdigest()


def text_of(job):
    sk = job.get("sk")
    if isinstance(sk, list):
        sk = " ".join(str(s) for s in sk)
    return (str(job.get("desc") or "") + " " + str(sk or ""))[:1200]


def call_gemini(key, prompt, model):
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 400,
                             "responseMimeType": "application/json"},
    }).encode()
    req = urllib.request.Request(API.format(model=model.strip(), key=key), data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=45) as r:
        data = json.loads(r.read().decode("utf-8", "ignore"))
    if "candidates" not in data:
        msg = (data.get("error") or {}).get("message", "no candidates in response")
        raise RuntimeError(f"Gemini: {msg}")
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


def enrich(key, job):
    prompt = PROMPT.format(cats=", ".join(CATS), title=job.get("t", ""),
                           org=job.get("o", ""), city=job.get("city", ""),
                           text=text_of(job))
    last = None
    for model in MODELS:
        try:
            return call_gemini(key, prompt, model)
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 429:
                raise
            continue                      # bad model / bad key -> next model
        except Exception as e:
            last = e
            continue
    raise last if last else RuntimeError("no response")


def apply(job, ai):
    if ai.get("cat") in CATS:
        job["cat"] = ai["cat"]
    if ai.get("el") in EDU:
        job["el"] = ai["el"]
    sk = [str(s)[:40] for s in (ai.get("sk") or []) if s][:3]
    if sk:
        job["sk"] = sk
    if ai.get("ai"):
        job["ai"] = str(ai["ai"])[:180]
    job["scam"] = bool(ai.get("scam"))
    return job


def main():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        print("GEMINI_API_KEY not set — skipping enrichment (site builds without it)")
        return

    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    files = [p for p in (LIVE, GOVT) if p.exists()]
    if not files:
        print("no data files to enrich")
        return

    done, fails = 0, 0
    for path in files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        changed = False
        for job in payload.get("jobs", []):
            if done >= MAX_PER_RUN:
                break
            k = key_of(job)
            if k in cache:
                apply(job, cache[k])
                changed = True
                continue
            try:
                ai = enrich(key, job)
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    print("  rate limited by Gemini — stopping this run cleanly")
                    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
                    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
                    print(f"enriched {done} listings this run")
                    return
                fails += 1
                print(f"  ! {job.get('t','')[:40]}: HTTP {e.code}")
                if fails >= 3:
                    print("  Gemini rejected three requests — check the key and model names. "
                          "Stopping; the site still builds.")
                    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
                    return
                continue
            except Exception as e:
                fails += 1
                print(f"  ! {job.get('t','')[:40]}: {type(e).__name__}: {str(e)[:110]}")
                if fails >= 3:
                    print("  three failures — stopping this run")
                    return
                continue
            fails = 0
            cache[k] = ai
            apply(job, ai)
            changed = True
            done += 1
            time.sleep(SLEEP)
        if changed:
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    print(f"enriched {done} listings; cache holds {len(cache)} records")


if __name__ == "__main__":
    main()
