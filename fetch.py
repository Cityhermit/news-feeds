"""Fetch every feed in feeds.opml and write site/data.json."""
import calendar, html, json, re, time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import feedparser
import requests

PER_FEED = 8
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
HEADERS = {"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"}


def clean(s, limit=None):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"\s+", " ", html.unescape(s)).strip()
    if limit and len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0] + "…"
    return s


def load_opml(path):
    cats = []
    for c in ET.parse(path).getroot().find("body"):
        feeds = [
            {"name": f.get("text") or f.get("title"), "url": f.get("xmlUrl"), "site": f.get("htmlUrl") or ""}
            for f in c.iter("outline")
            if f.get("xmlUrl")
        ]
        if feeds:
            cats.append({"name": c.get("text") or "Feeds", "feeds": feeds})
    return cats


def fetch(job):
    cat, feed = job
    try:
        r = requests.get(feed["url"], headers=HEADERS, timeout=25)
        r.raise_for_status()
        d = feedparser.parse(r.content)
        out = []
        for e in d.entries[:PER_FEED]:
            ts = e.get("published_parsed") or e.get("updated_parsed")
            desc = clean(e.get("summary", ""), 260)
            title = clean(e.get("title", "")) or clean(desc, 120)
            link = e.get("link", "")
            if not title or not link.startswith("http"):
                continue
            out.append({"title": title, "link": link, "t": calendar.timegm(ts) * 1000 if ts else 0,
                        "desc": desc, "src": feed["name"], "cat": cat})
        if not out:
            raise ValueError("no entries")
        return out, None
    except Exception as ex:  # one bad feed must not sink the rest
        print(f"FAILED {feed['name']}: {ex!r}")
        return [], feed["name"]


def main():
    cats = load_opml("feeds.opml")
    jobs = [(c["name"], f) for c in cats for f in c["feeds"]]
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(fetch, jobs))
    items = [i for r, _ in results for i in r]
    failed = [n for _, n in results if n]
    now = int(time.time() * 1000)
    for i in items:  # a feed with a wrong clock shouldn't sit on top forever
        i["t"] = min(i["t"], now)
    with open("site/data.json", "w", encoding="utf-8") as fh:
        json.dump({"when": now, "cats": cats, "items": items, "failed": failed}, fh, ensure_ascii=False)
    print(f"{len(items)} items from {len(jobs) - len(failed)}/{len(jobs)} feeds")
    if len(failed) == len(jobs):
        raise SystemExit("every feed failed")


if __name__ == "__main__":
    main()
