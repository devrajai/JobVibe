#!/usr/bin/env python3
"""Build index.html from template.html + data/site-data.json + data/live.json.

    python3 pipeline/fetch_sources.py   # refresh live postings (optional)
    python3 build.py                    # regenerate the site

Live postings are listed first and carry the employer's own apply URL.
"""
import json
import pathlib
import sys

root = pathlib.Path(__file__).parent
data = json.loads((root / "data" / "site-data.json").read_text(encoding="utf-8"))

govt_path = root / "data" / "govt-live.json"
if govt_path.exists():
    govt_live = json.loads(govt_path.read_text(encoding="utf-8"))
else:
    govt_live = {"fetched": "", "jobs": []}

live_path = root / "data" / "live.json"
if live_path.exists():
    live = json.loads(live_path.read_text(encoding="utf-8"))
else:
    live = {"fetched": "", "jobs": []}
live_jobs = live.get("jobs", [])
fetched = live.get("fetched") or "not yet fetched"

tpl = (root / "template.html").read_text(encoding="utf-8")
if "/*__SITE_DATA__*/" not in tpl:
    sys.exit("template.html is missing the /*__SITE_DATA__*/ placeholder")

# anything Gemini flagged as asking for money never reaches the page
live_jobs = [j for j in live_jobs if not j.get("scam")]
govt_live["jobs"] = [j for j in govt_live.get("jobs", []) if not j.get("scam")]
jobs = live_jobs + govt_live.get("jobs", []) + data["jobs"]
pairs = [("JOBS", jobs), ("GOVT", data["govt"]), ("WORKERS", data["workers"]),
         ("COURSES", data["courses"]), ("REVIEWS", data["reviews"])]

block = "\n".join(
    f"const {name} = {json.dumps(value, ensure_ascii=False)};" for name, value in pairs
)
cs_path = root / "data" / "city-state.json"
citystate = json.loads(cs_path.read_text(encoding="utf-8")) if cs_path.exists() else {"cities": {}, "aliases": {}, "special": {}}
block += f"\nconst LIVE = {json.dumps(live_jobs, ensure_ascii=False)};"
ss_path = root / "data" / "state-sources.json"
state_sources = json.loads(ss_path.read_text(encoding="utf-8")) if ss_path.exists() else {"states": []}
block += f"\nconst STATE_SOURCES = {json.dumps(state_sources.get('states', []), ensure_ascii=False)};"
block += f"\nconst CITYSTATE = {json.dumps({'cities': citystate.get('cities', {}), 'aliases': citystate.get('aliases', {})}, ensure_ascii=False)};"
block += f"\nconst LIVE_DATE = {json.dumps(fetched)};"

(root / "index.html").write_text(tpl.replace("/*__SITE_DATA__*/", block), encoding="utf-8")

fields = sorted({j["cat"] for j in jobs})
print(f"built index.html — {len(jobs)} listings ({len(live_jobs)} live, "
      f"{len(govt_live.get('jobs', []))} government) across "
      f"{len(fields)} fields, {len(data['workers'])} workers, "
      f"{len(data['courses'])} courses, {len(data['reviews'])} reviews")


# ============================================================
#  SEO PAGES — one per (course x city) that actually has jobs
# ============================================================
import re as _re
from datetime import date as _date, timedelta as _td

def slug(s):
    s = _re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s

def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))

today = _date.today()
groups = {}
for j in jobs:
    if j.get("sample"):
        continue
    city_clean = _re.sub(r",\s*India$", "", j.get("city", "")).strip() or "India"
    groups.setdefault((j["cat"], city_clean), []).append(j)

PAGE_CSS = """
:root{--ink:#0b1220;--body:#334155;--muted:#6b7a90;--line:#e4e9f0;--brand:#1d4ed8;--bg:#f5f7fb}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font-family:"Segoe UI",system-ui,-apple-system,Roboto,Arial,sans-serif;line-height:1.55}
.wrap{max-width:820px;margin:0 auto;padding:0 18px}
header{background:#fff;border-bottom:1px solid var(--line);padding:12px 0}
header a{color:var(--ink);text-decoration:none;font-weight:800;font-size:17px}
main{padding:26px 0 60px}h1{font-size:clamp(21px,3.2vw,29px);letter-spacing:-.6px;margin:0 0 8px}
.sub{color:var(--body);margin:0 0 22px;font-size:14.5px}
.job{background:#fff;border:1px solid var(--line);border-radius:13px;padding:16px;margin-bottom:12px}
.job h2{margin:0 0 3px;font-size:15.5px}.org{color:var(--muted);font-size:13px}
.meta{display:flex;gap:12px;flex-wrap:wrap;font-size:12.5px;color:#4a5a72;margin-top:7px}
.ai{font-size:13px;color:var(--body);margin-top:8px}
a.apply{display:inline-block;margin-top:11px;background:var(--brand);color:#fff;padding:8px 15px;
border-radius:9px;font-size:13.5px;font-weight:700;text-decoration:none}
.back{display:inline-block;margin-bottom:16px;color:var(--brand);font-size:13px;text-decoration:none}
footer{border-top:1px solid var(--line);background:#fff;padding:18px 0;font-size:12.5px;color:var(--muted)}
.empty{background:#fff;border:1px dashed #cbd5e1;border-radius:13px;padding:34px;text-align:center;color:var(--muted)}
"""

made = []
for (cat, city), group in groups.items():
    if not group:
        continue
    name = f"{slug(cat)}-jobs-in-{slug(city)}.html"
    made.append((name, cat, city, len(group)))

    cards, ld = [], []
    for j in group:
        posted = (today - _td(days=int(j.get("days", 0) or 0))).isoformat()
        url = j.get("url") or "../index.html"
        cards.append(f"""<article class="job">
  <h2>{esc(j['t'])}</h2>
  <div class="org">{esc(j['o'])} · {esc(j.get('area') or j['city'])}</div>
  <div class="meta"><span>{esc(j.get('salTxt',''))}</span><span>{esc(j.get('mode','On-site'))}</span>
  <span>Posted {esc(posted)}</span>{f"<span>Last date {esc(j['last_date'])}</span>" if j.get('last_date') else ""}</div>
  {f'<div class="ai">{esc(j["ai"])}</div>' if j.get('ai') else ""}
  <a class="apply" href="{esc(url)}" target="_blank" rel="noopener">Apply / see the notice →</a>
</article>""")
        item = {"@context": "https://schema.org", "@type": "JobPosting",
                "title": j["t"], "datePosted": posted,
                "hiringOrganization": {"@type": "Organization", "name": j["o"]},
                "jobLocation": {"@type": "Place",
                                "address": {"@type": "PostalAddress",
                                            "addressLocality": j["city"],
                                            "addressCountry": "IN"}},
                "employmentType": "FULL_TIME", "directApply": False}
        if j.get("last_date"):
            item["validThrough"] = j["last_date"]
        if j.get("salTxt") and "₹" in j["salTxt"]:
            nums = [int(x.replace(",", "")) for x in _re.findall(r"₹\s?([0-9][0-9,]*)", j["salTxt"])]
            if nums:
                item["baseSalary"] = {"@type": "MonetaryAmount", "currency": "INR",
                    "value": {"@type": "QuantitativeValue", "minValue": min(nums),
                              "maxValue": max(nums), "unitText": "MONTH"}}
        ld.append(item)

    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(cat)} jobs in {esc(city)} — JobVibe</title>
<meta name="description" content="{len(group)} verified {esc(cat.lower())} job{'s' if len(group)!=1 else ''} in {esc(city)}, each linking to the employer or the official notice. Updated {today.isoformat()}.">
<link rel="canonical" href="https://devrajai.github.io/JobVibe/{name}">
<script type="application/ld+json">{json.dumps(ld)}</script>
<style>{PAGE_CSS}</style></head><body>
<header><div class="wrap"><a href="../index.html">JobVibe</a></div></header>
<main class="wrap">
<a class="back" href="../index.html">← All jobs and filters</a>
<h1>{esc(cat)} jobs in {esc(city)}</h1>
<p class="sub">{len(group)} opening{'s' if len(group)!=1 else ''} we could verify in {esc(city)}, checked on {today.strftime('%d %b %Y')}.
Every link opens the employer's own page or an official notice — we do not list demo vacancies.</p>
{''.join(cards)}
</main>
<footer><div class="wrap">JobVibe — free for job seekers. Never pay for a job.
<a href="../index.html">Back to all listings</a></div></footer>
</body></html>"""
    (root / name).write_text(html, encoding="utf-8")

# sitemap
urls = ["https://devrajai.github.io/JobVibe/"] + \
       [f"https://devrajai.github.io/JobVibe/{n}" for n, *_ in made]
sitemap = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           + "".join(f"  <url><loc>{u}</loc><lastmod>{today.isoformat()}</lastmod></url>\n" for u in urls)
           + "</urlset>\n")
(root / "sitemap.xml").write_text(sitemap, encoding="utf-8")
(root / "robots.txt").write_text(
    "User-agent: *\nAllow: /\nSitemap: https://devrajai.github.io/JobVibe/sitemap.xml\n", encoding="utf-8")

# internal links on the home page so Google can find them
links = "".join(f'<a href="{n}">{esc(c)} jobs in {esc(ci)} ({k})</a>' for n, c, ci, k in made)
tpl_out = (root / "index.html").read_text(encoding="utf-8")
if "<!--CITYLINKS-->" in tpl_out:
    tpl_out = tpl_out.replace("<!--CITYLINKS-->",
        f'<div style="display:flex;gap:10px;flex-wrap:wrap;font-size:12.5px">'
        f'{links}</div>' if links else "")
    (root / "index.html").write_text(tpl_out, encoding="utf-8")

print(f"seo: {len(made)} city pages + sitemap.xml + robots.txt")
for n, c, ci, k in made[:8]:
    print(f"  {n}  ({k} jobs)")
