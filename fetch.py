"""Fetch every feed in feeds.opml, rank the stories, and write site/data.json."""
import calendar, html, json, math, re, time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import feedparser
import requests

PER_FEED = 10
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
HEADERS = {"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"}


def clean(s, limit=None):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"\s+", " ", html.unescape(s)).strip()
    if limit and len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0] + "…"
    return s


def image(e):
    """Best guess at a story's picture, from the places feeds usually put one."""
    cands = []
    for m in e.get("media_content", []) or []:
        if m.get("url") and (m.get("medium") in (None, "image") and not str(m.get("type", "")).startswith(("video", "audio"))):
            cands.append((int(m.get("width") or 0), m["url"]))
    for m in e.get("media_thumbnail", []) or []:
        if m.get("url"):
            cands.append((int(m.get("width") or 0) or -1, m["url"]))
    for l in e.get("links", []) or []:
        if l.get("rel") == "enclosure" and str(l.get("type", "")).startswith("image") and l.get("href"):
            cands.append((0, l["href"]))
    if cands:
        url = max(cands, key=lambda c: c[0])[1]
    else:
        body = " ".join([c.get("value", "") for c in e.get("content", []) or []] + [e.get("summary", "")])
        m = re.search(r"<img[^>]+src=[\"']([^\"']+)[\"']", body)
        url = html.unescape(m.group(1)) if m else ""
    if url.startswith("//"):
        url = "https:" + url
    if not url.startswith("https://") or re.search(r"(pixel|spacer|feedburner|gravatar|emoji|/1x1|\.gif)", url, re.I):
        return ""
    return url


def has_word(text, word):
    return re.search(r"(?<!\w)" + re.escape(word), text) is not None


def rank(items, pri, now):
    """Score each story, then order them so no one source or section hogs the top."""
    secs = pri.get("sections", {})
    boost = [w.lower() for w in pri.get("boost", [])]
    bury = [w.lower() for w in pri.get("bury", [])]
    for i in items:
        text = (i["title"] + " " + i["desc"]).lower()
        link = i["link"].lower()
        age_h = max(0.0, (now - i["t"]) / 3.6e6) if i["t"] else 96.0
        fresh = max(0.12, 0.5 ** (age_h / 24))
        hits = sum(1 for w in boost if has_word(text, w))
        miss = sum(1 for w in bury if has_word(text, w)) + sum(1 for p in pri.get("bury_links", []) if p in link)
        s = secs.get(i["cat"], 0.5) * fresh * (1 + 0.35 * min(hits, 3)) * (0.3 ** min(miss, 2))
        if i["img"]:
            s *= 1.08
        i["_s"] = s
    pool = sorted(items, key=lambda i: -i["_s"])
    out, by_src, by_cat = [], {}, {}
    while pool:
        best = max(pool[:80], key=lambda i: i["_s"] * 0.55 ** by_src.get(i["src"], 0) * 0.88 ** by_cat.get(i["cat"], 0))
        pool.remove(best)
        by_src[best["src"]] = by_src.get(best["src"], 0) + 1
        by_cat[best["cat"]] = by_cat.get(best["cat"], 0) + 1
        best["r"] = len(out)
        del best["_s"]
        out.append(best)
        if len(out) % 12 == 0:  # ease off, so later rows get variety again
            by_src = {k: v - 1 for k, v in by_src.items() if v > 1}
            by_cat = {}
    return out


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
                        "desc": desc, "img": image(e), "src": feed["name"], "cat": cat})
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
    with open("priorities.json", encoding="utf-8") as fh:
        pri = json.load(fh)
    items = rank(items, pri, now)
    order = sorted(cats, key=lambda c: -pri.get("sections", {}).get(c["name"], 0.5))
    with open("site/data.json", "w", encoding="utf-8") as fh:
        json.dump({"when": now, "cats": order, "items": items, "failed": failed}, fh, ensure_ascii=False)
    print(f"{len(items)} items from {len(jobs) - len(failed)}/{len(jobs)} feeds")
    if len(failed) == len(jobs):
        raise SystemExit("every feed failed")


if __name__ == "__main__":
    main()
