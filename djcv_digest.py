"""
Davy Jones' Card Vault — Daily Business Digest
================================================
Runs every morning via GitHub Actions.
Sends a single ntfy notification with:
  - Top tournament results from One Piece Top Decks
  - Hot posts from r/OnePieceTCG
  - Price movements on your watchlist cards (PriceCharting)

SETUP:
  1. Set NTFY_CHANNEL below to your ntfy channel name
  2. Add cards to WATCHLIST with your buy/sell thresholds
  3. Push to GitHub, add workflow file (djcv_workflow.yml)
"""

import requests
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from bs4 import BeautifulSoup

# ── CONFIG ──────────────────────────────────────────────────
NTFY_CHANNEL   = "davyjones-prices"   # your ntfy channel name
NTFY_SERVER    = "https://ntfy.sh"

# Cards to track — PriceCharting slug and your thresholds (AUD)
# Find slug by searching the card on pricecharting.com and copying the URL
WATCHLIST = [
    {"name": "OP15-118 Enel SEC",       "slug": "one-piece-adventure-on-kamis-island/op15-118-enel",           "alert_below": 120, "alert_above": 200},
    {"name": "OP15-119 Luffy SEC",      "slug": "one-piece-adventure-on-kamis-island/op15-119-monkey-d-luffy", "alert_below": 80,  "alert_above": 150},
    {"name": "OP15-046 Sabo SR",        "slug": "one-piece-adventure-on-kamis-island/op15-046-sabo",           "alert_below": 15,  "alert_above": 40},
    {"name": "OP15-053 Rebecca SR",     "slug": "one-piece-adventure-on-kamis-island/op15-053-rebecca",        "alert_below": 10,  "alert_above": 30},
    {"name": "PRB02-008 Marco",         "slug": "one-piece-premium-booster/prb02-008-marco",                   "alert_below": 40,  "alert_above": 80},
    {"name": "OP13-082 Five Elders",    "slug": "one-piece-carrying-on-his-will/op13-082-the-five-elders",     "alert_below": 12,  "alert_above": 30},
    {"name": "OP10-045 Cavendish",      "slug": "one-piece-the-best/op10-045-cavendish",                       "alert_below": 3,   "alert_above": 15},
]

AUD_RATE = 1.55  # USD to AUD conversion rate — update manually as needed

# ── REDDIT ───────────────────────────────────────────────────
def get_reddit_posts():
    """Fetch top posts from r/OnePieceTCG from the last 24 hours via RSS."""
    try:
        url = "https://www.reddit.com/r/OnePieceTCG/top.rss?t=day&limit=10"
        headers = {"User-Agent": "DavyJonesCardVault/1.0"}
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code != 200:
            return []

        root = ET.fromstring(resp.content)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        posts = []

        for entry in root.findall("atom:entry", ns)[:5]:
            title = entry.find("atom:title", ns)
            link  = entry.find("atom:link", ns)
            if title is not None and link is not None:
                posts.append({
                    "title": title.text.strip(),
                    "url":   link.get("href", "")
                })
        return posts
    except Exception as e:
        return []


# ── ONE PIECE TOP DECKS ───────────────────────────────────────
def get_top_decks():
    """Scrape latest tournament results from onepiecetopdecks.com"""
    try:
        url = "https://onepiecetopdecks.com/deck-list/japan-op-15-deck-list-adventure-on-kamis-island/"
        headers = {"User-Agent": "DavyJonesCardVault/1.0"}
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code != 200:
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        results = []

        # Find tournament result entries
        rows = soup.find_all("tr") or []
        for row in rows[:8]:
            cells = row.find_all("td")
            if len(cells) >= 3:
                leader   = cells[0].get_text(strip=True)
                place    = cells[1].get_text(strip=True) if len(cells) > 1 else ""
                tourney  = cells[2].get_text(strip=True) if len(cells) > 2 else ""
                if leader and len(leader) > 2:
                    results.append(f"{place} · {leader} · {tourney}")

        return results[:5] if results else []
    except Exception:
        return []


# ── PRICECHARTING ─────────────────────────────────────────────
def get_price(slug):
    """Fetch current market price from PriceCharting for a card."""
    try:
        url = f"https://www.pricecharting.com/game/{slug}"
        headers = {"User-Agent": "Mozilla/5.0"}
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code != 200:
            return None

        soup = BeautifulSoup(resp.text, "html.parser")

        # PriceCharting stores price in #used_price or #complete_price
        for price_id in ["#used_price", "#complete_price", "#new_price"]:
            el = soup.select_one(price_id + " .price")
            if el:
                text = el.get_text(strip=True).replace("$", "").replace(",", "")
                try:
                    usd = float(text)
                    return round(usd * AUD_RATE, 2)
                except ValueError:
                    continue
        return None
    except Exception:
        return None


def get_watchlist_prices():
    """Check all watchlist cards and flag any that hit thresholds."""
    alerts   = []
    snapshot = []

    for card in WATCHLIST:
        price = get_price(card["slug"])
        if price is None:
            snapshot.append(f"  {card['name']}: N/A")
            continue

        snapshot.append(f"  {card['name']}: AU${price:.2f}")

        if price <= card["alert_below"]:
            alerts.append(f"BUY SIGNAL · {card['name']} · AU${price:.2f} (below AU${card['alert_below']})")
        elif price >= card["alert_above"]:
            alerts.append(f"SELL SIGNAL · {card['name']} · AU${price:.2f} (above AU${card['alert_above']})")

    return alerts, snapshot


# ── SEND NOTIFICATION ────────────────────────────────────────
def send_ntfy(title, message, priority="default", tags=""):
    """Send a push notification via ntfy.sh"""
    try:
        headers = {
            "Title":    title,
            "Priority": priority,
        }
        if tags:
            headers["Tags"] = tags

        requests.post(
            f"{NTFY_SERVER}/{NTFY_CHANNEL}",
            data=message.encode("utf-8"),
            headers=headers,
            timeout=10
        )
    except Exception as e:
        print(f"ntfy error: {e}")


# ── MAIN ─────────────────────────────────────────────────────
def main():
    today = datetime.now(timezone.utc).strftime("%d %b %Y")
    sections = []

    # Price alerts
    price_alerts, price_snapshot = get_watchlist_prices()

    if price_alerts:
        send_ntfy(
            title    = f"PRICE ALERT · {len(price_alerts)} signal(s)",
            message  = "\n".join(price_alerts),
            priority = "high",
            tags     = "moneybag"
        )

    # Tournament results
    top_decks = get_top_decks()
    if top_decks:
        sections.append("TOURNAMENT RESULTS\n" + "\n".join(top_decks))

    # Reddit hot posts
    reddit_posts = get_reddit_posts()
    if reddit_posts:
        post_lines = [f"· {p['title']}" for p in reddit_posts]
        sections.append("r/OnePieceTCG TODAY\n" + "\n".join(post_lines))

    # Price snapshot
    sections.append("PRICE SNAPSHOT\n" + "\n".join(price_snapshot))

    # Send daily digest
    if sections:
        digest = "\n\n".join(sections)
        send_ntfy(
            title   = f"DJCV Daily Digest · {today}",
            message = digest,
            tags    = "card_index_dividers"
        )
        print("Digest sent.")
    else:
        print("Nothing to report today.")


if __name__ == "__main__":
    main()
