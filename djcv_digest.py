"""
DAVY JONES CARD VAULT — DAILY DIGEST

Sends ntfy notifications with:
  - Price alerts (one per card, high priority) when thresholds are hit
  - Daily digest with tournament results + decklists, r/OnePieceTCG hot posts,
    and watchlist price snapshot
"""

import re
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote
from bs4 import BeautifulSoup

# ── CONFIG ──────────────────────────────────────────────────
NTFY_CHANNEL = "davyjones-prices"
NTFY_SERVER  = "https://ntfy.sh"
AUD_RATE     = 1.55  # USD → AUD — update manually as needed

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Cache-Control": "no-cache",
}

# ── NEW BUYLIST (April 2026, current meta-driven) ────────────
# Rationale:
#   - OP11 Purple Luffy is dominant tier-1 JP meta leader
#   - EB04 Koby Manga is the hottest chase card (released Jan 2026)
#   - OP15 Enel & Luffy Manga kept from original watchlist (your OP15 stock)
#   - OP10 God Thread is the universal tech staple
#   - OP02-018 Shanks Manga is a long-term safe-hold
#
# Thresholds are in AUD. Tune after first successful fetches.
WATCHLIST = [
    # — OP11 Fist of Divine Speed (current JP meta) —
    {"name": "OP11-040 Luffy Alt",   "slug": "one-piece-japanese-fist-of-divine-speed/monkeydluffy-alternate-art-op11-040", "alert_below": 150, "alert_above": 350},
    {"name": "OP11-040 Luffy Manga", "slug": "one-piece-japanese-fist-of-divine-speed/monkeydluffy-manga-op11-040",         "alert_below": 400, "alert_above": 900},

    # — EB04 Egghead Crisis (Jan 2026 release, hot chase) —
    {"name": "EB04-044 Koby Manga",  "slug": "one-piece-japanese-extra-booster-memorial-collection/koby-manga-eb04-044",     "alert_below": 700, "alert_above": 1500},

    # — OP15 Adventure on Kami's Island (your existing stock) —
    {"name": "OP15-118 Enel Manga",  "slug": "one-piece-japanese-adventure-on-kami's-island/enel-manga-op15-118",           "alert_below": 150, "alert_above": 400},
    {"name": "OP15-119 Luffy Manga", "slug": "one-piece-japanese-adventure-on-kami's-island/monkeydluffy-manga-op15-119",   "alert_below": 100, "alert_above": 250},
    {"name": "OP15-058 Enel Alt",    "slug": "one-piece-japanese-adventure-on-kami's-island/enel-alternate-art-op15-058",   "alert_below": 40,  "alert_above": 100},

    # — Cross-set staples —
    {"name": "OP10-079 God Thread",  "slug": "one-piece-japanese-royal-bloodlines/god-thread-op10-079",                     "alert_below": 5,   "alert_above": 15},
    {"name": "OP02-018 Shanks Mnga", "slug": "one-piece-japanese-paramount-war/shanks-manga-op02-018",                      "alert_below": 200, "alert_above": 600},
]

# NOTE: some slugs (marked with guessed set names like "royal-bloodlines" or
# "extra-booster-memorial-collection") are pattern-guesses. If a card returns
# repeated HTTP 404 in the logs, Google the card on pricecharting.com, copy the
# exact URL slug from the address bar, and paste it in above.


# ── REDDIT ───────────────────────────────────────────────────
def get_reddit_posts():
    try:
        url = "https://www.reddit.com/r/OnePieceTCG/top.rss?t=day&limit=10"
        headers = {"User-Agent": "DavyJonesCardVault/1.0"}
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code != 200:
            print(f"[reddit] HTTP {resp.status_code}")
            return []

        root = ET.fromstring(resp.content)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        posts = []
        for entry in root.findall("atom:entry", ns)[:5]:
            title = entry.find("atom:title", ns)
            if title is not None:
                posts.append({"title": title.text.strip()})
        return posts
    except Exception as e:
        print(f"[reddit] Error: {e}")
        return []


# ── LIMITLESS TCG — tournament + decklist scraping ───────────
LIMITLESS_BASE = "https://onepiece.limitlesstcg.com"


def get_latest_tournament():
    """Return {name, url} for most recent completed tournament."""
    try:
        url = f"{LIMITLESS_BASE}/tournaments/completed"
        resp = requests.get(url, headers=BROWSER_HEADERS, timeout=15)
        if resp.status_code != 200:
            print(f"[limitless] Tournaments page HTTP {resp.status_code}")
            return None

        soup = BeautifulSoup(resp.text, "html.parser")
        link = soup.select_one("a[href^='/tournaments/']:not([href$='/completed'])")
        if not link:
            print("[limitless] No tournament link found")
            return None

        return {
            "name": link.get_text(strip=True) or "Latest tournament",
            "url":  LIMITLESS_BASE + link.get("href"),
        }
    except Exception as e:
        print(f"[limitless] Tournament fetch error: {e}")
        return None


def get_top_decks(tourney_url, n=3):
    """Return top-N decks: [{place, leader, player, deck_url}, ...]"""
    try:
        url = tourney_url.rstrip("/") + "/decklists"
        resp = requests.get(url, headers=BROWSER_HEADERS, timeout=15)
        if resp.status_code != 200:
            print(f"[limitless] Decklists page HTTP {resp.status_code}")
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        decks = []
        for row in soup.select("table tr")[1:n+1]:
            cells = row.find_all("td")
            if len(cells) < 2:
                continue
            place_text  = cells[0].get_text(strip=True) if cells else ""
            player_text = cells[1].get_text(strip=True) if len(cells) > 1 else ""
            leader_text = cells[2].get_text(strip=True) if len(cells) > 2 else ""
            deck_link   = row.select_one("a[href*='/decklist']") or row.select_one("a[href*='/decks/']")
            deck_url    = (LIMITLESS_BASE + deck_link.get("href")) if deck_link else None

            decks.append({
                "place":    place_text,
                "player":   player_text,
                "leader":   leader_text,
                "deck_url": deck_url,
            })
        return decks
    except Exception as e:
        print(f"[limitless] Decks fetch error: {e}")
        return []


def get_decklist_cards(deck_url):
    """Return grouped decklist: {'Leader': [...], 'Character': [...], etc.}"""
    if not deck_url:
        return None
    try:
        resp = requests.get(deck_url, headers=BROWSER_HEADERS, timeout=15)
        if resp.status_code != 200:
            return None

        soup = BeautifulSoup(resp.text, "html.parser")
        groups = {"Leader": [], "Character": [], "Event": [], "Stage": []}
        current = "Character"

        for el in soup.select(".decklist, .deck-list, .cards, main, article"):
            for child in el.descendants:
                text = getattr(child, "get_text", lambda **_: "")(strip=True) if hasattr(child, "get_text") else ""
                if not text:
                    continue
                for section in groups.keys():
                    if text.lower().startswith(section.lower()) and len(text) < 30:
                        current = section
                        break
                m = re.match(r"^\s*(\d+)\s*[xX×]?\s+(.{3,120}?)\s*$", text)
                if m and not any(text.lower().startswith(s.lower()) for s in groups):
                    count, name = m.group(1), m.group(2)
                    groups[current].append(f"{count}x {name}")

        for k, v in groups.items():
            seen = set()
            groups[k] = [x for x in v if not (x in seen or seen.add(x))]

        total = sum(len(v) for v in groups.values())
        return groups if total > 1 else None
    except Exception as e:
        print(f"[limitless] Decklist parse error: {e}")
        return None


# ── PRICECHARTING ─────────────────────────────────────────────
def get_price(slug):
    """Fetch current market price (USD→AUD) from PriceCharting."""
    try:
        safe_slug = "/".join(quote(part, safe="-_") for part in slug.split("/"))
        url = f"https://www.pricecharting.com/game/{safe_slug}"

        resp = requests.get(url, headers=BROWSER_HEADERS, timeout=15)
        if resp.status_code != 200:
            print(f"[price] HTTP {resp.status_code} — {slug}")
            return None

        soup = BeautifulSoup(resp.text, "html.parser")
        selectors = [
            "td#used_price span.js-price",
            "td#used_price span.price",
            "td#complete_price span.js-price",
            "td#complete_price span.price",
            "span.js-price",
            "td.price span",
            "#full_details td.price",
        ]
        for sel in selectors:
            el = soup.select_one(sel)
            if not el:
                continue
            text = el.get_text(strip=True).replace("$", "").replace(",", "").split()[0]
            try:
                usd = float(text)
                return round(usd * AUD_RATE, 2)
            except ValueError:
                continue

        print(f"[price] No price selector matched — {slug}")
        return None
    except Exception as e:
        print(f"[price] Error for {slug}: {e}")
        return None


# ── SEND NOTIFICATION ────────────────────────────────────────
def send_ntfy(title, message, priority="default", tags="", markdown=True):
    try:
        headers = {"Title": title, "Priority": priority}
        if tags:
            headers["Tags"] = tags
        if markdown:
            headers["Markdown"] = "yes"
        requests.post(
            f"{NTFY_SERVER}/{NTFY_CHANNEL}",
            data=message.encode("utf-8"),
            headers=headers,
            timeout=10,
        )
    except Exception as e:
        print(f"[ntfy] Error: {e}")


# ── FORMATTING HELPERS ───────────────────────────────────────
def format_price_row(name, price, width=22):
    price_str = f"${price:.2f}" if price is not None else "N/A"
    return f"{name[:width].ljust(width)} {price_str:>8}"


def format_alert(card, price, direction):
    if direction == "buy":
        emoji, label = "🔴", "BUY SIGNAL"
        target = f"Target: below AU${card['alert_below']:.2f}"
    else:
        emoji, label = "🟢", "SELL SIGNAL"
        target = f"Target: above AU${card['alert_above']:.2f}"

    return (
        f"## {emoji} {label}\n\n"
        f"**{card['name']}**\n\n"
        f"**AU${price:.2f}**\n\n"
        f"{target}"
    )


def format_decklist(groups):
    """Render a parsed decklist as a markdown code block grouped by type."""
    lines = []
    for section in ["Leader", "Character", "Event", "Stage"]:
        cards = groups.get(section, [])
        if not cards:
            continue
        total = sum(int(c.split("x")[0]) for c in cards)
        lines.append(f"{section} ({total})")
        for c in cards:
            lines.append(f"  {c}")
        lines.append("")
    return "```\n" + "\n".join(lines).rstrip() + "\n```"


# ── MAIN ─────────────────────────────────────────────────────
def main():
    today = datetime.now(timezone.utc).strftime("%d %b %Y")

    # ── Prices + alerts ──
    price_snapshot = []
    for card in WATCHLIST:
        price = get_price(card["slug"])
        price_snapshot.append((card["name"], price))
        if price is None:
            continue

        if price <= card["alert_below"]:
            send_ntfy(
                title    = f"🔴 BUY · {card['name']} · AU${price:.2f}",
                message  = format_alert(card, price, "buy"),
                priority = "high",
                tags     = "moneybag",
            )
        elif price >= card["alert_above"]:
            send_ntfy(
                title    = f"🟢 SELL · {card['name']} · AU${price:.2f}",
                message  = format_alert(card, price, "sell"),
                priority = "high",
                tags     = "moneybag",
            )

    # ── Build digest ──
    sections = []

    price_lines = [format_price_row(n, p) for n, p in price_snapshot]
    sections.append(
        "## 💰 Watchlist\n\n```\n" + "\n".join(price_lines) + "\n```"
    )

    tournament = get_latest_tournament()
    if tournament:
        decks = get_top_decks(tournament["url"], n=3)
        if decks:
            parts = [f"## 🏆 {tournament['name']}\n"]
            for i, d in enumerate(decks, 1):
                header = f"**{i}. {d['leader'] or d['player']}**"
                if d["player"] and d["leader"]:
                    header += f" — {d['player']}"
                parts.append(header)
                cards = get_decklist_cards(d["deck_url"])
                if cards:
                    parts.append(format_decklist(cards))
                elif d["deck_url"]:
                    parts.append(f"[View decklist]({d['deck_url']})")
                parts.append("")
            sections.append("\n".join(parts).rstrip())

    reddit_posts = get_reddit_posts()
    if reddit_posts:
        lines = "\n".join(f"• {p['title']}" for p in reddit_posts)
        sections.append(f"## 🔥 r/OnePieceTCG\n\n{lines}")

    if sections:
        digest = "\n\n---\n\n".join(sections)
        send_ntfy(
            title   = f"DJCV · {today}",
            message = digest,
            tags    = "card_index_dividers",
        )
        print("Digest sent.")
    else:
        print("Nothing to report today.")


if __name__ == "__main__":
    main()
