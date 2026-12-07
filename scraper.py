"""Scrape every Bellhaven community from the public website.

Walks the paginated /communities listing (following the pager rather than
guessing page counts, since out-of-range pages silently return the last page),
then fetches each community detail page for the full address and care offerings.
"""
import re
import requests
from bs4 import BeautifulSoup

from config import SITE_BASE

session = requests.Session()
session.headers["User-Agent"] = "bellhaven-crm-sync/1.0"


def _get(url):
    r = session.get(url, timeout=30)
    r.raise_for_status()
    return BeautifulSoup(r.text, "html.parser")


DETAIL_HREF = re.compile(r"^/communities/[a-z0-9-]+/?$")


def _detail_slugs(soup):
    return [a["href"].rstrip("/").rsplit("/", 1)[-1] for a in soup.find_all("a", href=DETAIL_HREF)]


def list_slugs():
    """Every community slug: the paginated directory PLUS any community linked
    from the home/about pages. (The directory does not list everything: in the
    current site, a newly acquired community is only linked from a homepage banner.)"""
    slugs = []

    def add(found):
        for s in found:
            if s not in slugs:
                slugs.append(s)

    seen_pages = set()
    url = f"{SITE_BASE}/communities"
    while url and url not in seen_pages:
        seen_pages.add(url)
        soup = _get(url)
        add(_detail_slugs(soup))
        nxt = soup.find("a", string=re.compile("Next"))
        url = f"{SITE_BASE}{nxt['href']}" if nxt else None

    for path in ("/", "/about"):
        try:
            add(_detail_slugs(_get(f"{SITE_BASE}{path}")))
        except requests.HTTPError:
            pass
    return slugs


def parse_detail(slug):
    url = f"{SITE_BASE}/communities/{slug}"
    soup = _get(url)
    fields = {}
    for dt in soup.select("dl.detail dt"):
        fields[dt.get_text(strip=True).lower()] = dt.find_next_sibling("dd")

    addr_dd = fields.get("address")
    lines = [s.strip() for s in addr_dd.stripped_strings] if addr_dd else []
    street = lines[0] if lines else ""
    city = state = zipc = ""
    if len(lines) > 1:
        m = re.match(r"^(.*?),\s*([A-Z]{2})\s+(\d{5})", lines[-1])
        if m:
            city, state, zipc = m.groups()

    care = [b.get_text(strip=True) for b in fields["care offerings"].select(".badge")] if "care offerings" in fields else []
    txt = lambda k: fields[k].get_text(" ", strip=True) if k in fields else ""
    return {
        "slug": slug,
        "url": url,
        "name": soup.select_one(".wrap h1").get_text(strip=True),
        "street": street,
        "city": city,
        "state": state,
        "zip": zipc,
        "care_offerings": care,
        "administrator": txt("administrator"),
        "phone": txt("phone"),
    }


def scrape():
    return [parse_detail(s) for s in list_slugs()]


if __name__ == "__main__":
    import json
    print(json.dumps(scrape(), indent=2))
