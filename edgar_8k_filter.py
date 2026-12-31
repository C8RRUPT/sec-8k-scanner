import gzip
import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET

TARGET_ITEMS = {"1.01", "2.01", "2.02", "8.01"}
STATE_FILE = "seen_8k_accessions.json"
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "")
USER_AGENT = "CatalystScanner/1.0 (leonardopazvega@gmail.com)"

# Optional noise filter for non-equity / credit / FHLB filers
SKIP_NAME_PATTERNS = (
    "federal home loan bank",
    "private credit",
    "bdc",
    "mortgage trust",
    "collateralized",
)

SEC_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept-Encoding": "gzip, deflate",
}

FEED_URL = (
    "https://www.sec.gov/cgi-bin/browse-edgar"
    "?action=getcurrent&type=8-K&owner=exclude&count=100&output=atom"
)


def fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers=SEC_HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return raw


TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"


def load_tickers() -> dict[int, str]:
    """Map CIK -> ticker. Returns {} if the lookup fails, so alerts still send."""
    try:
        data = json.loads(fetch_bytes(TICKERS_URL))
        tickers: dict[int, str] = {}
        for row in data.values():
            # A company can have several tickers; keep the first one listed
            tickers.setdefault(int(row["cik_str"]), row["ticker"])
        return tickers
    except Exception as exc:
        print(f"Ticker lookup failed: {exc}")
        return {}


def find_ticker(title: str, tickers: dict[int, str]) -> str:
    match = re.search(r"\((\d{10})\)", title)  # CIK in the feed title
    if not match:
        return "N/A"
    return tickers.get(int(match.group(1)), "N/A")


def load_seen() -> dict[str, None]:
    if not os.path.exists(STATE_FILE):
        return {}
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        return dict.fromkeys(json.load(f))  # keeps insertion order


def save_seen(seen: dict[str, None]) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(list(seen)[-2000:], f, indent=2)


def send_discord(message: str) -> None:
    if not DISCORD_WEBHOOK_URL:
        return
    payload = json.dumps({"content": message[:1950]}).encode("utf-8")
    req = urllib.request.Request(
        DISCORD_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15):
        pass


def parse_feed() -> list[dict]:
    xml_bytes = fetch_bytes(FEED_URL)
    root = ET.fromstring(xml_bytes)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    entries = []

    for entry in root.findall("atom:entry", ns):
        title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
        summary = (entry.findtext("atom:summary", default="", namespaces=ns) or "").strip()
        updated = (entry.findtext("atom:updated", default="", namespaces=ns) or "").strip()
        link_el = entry.find("atom:link", ns)
        link = link_el.attrib.get("href", "") if link_el is not None else ""

        # Extract accession number from id/link if present
        entry_id = (entry.findtext("atom:id", default="", namespaces=ns) or "").strip()
        acc_match = re.search(r"accession-number=([0-9-]+)", entry_id + " " + link)
        accession = acc_match.group(1) if acc_match else entry_id

        # Extract 8-K item codes, only when preceded by "Item"
        items = set(re.findall(r"Item\s+(1\.01|2\.01|2\.02|8\.01)\b", summary))

        entries.append(
            {
                "accession": accession,
                "title": title,
                "summary": summary,
                "updated": updated,
                "link": link,
                "items": sorted(items),
            }
        )

    return entries


def check_market_wide() -> None:
    seen = load_seen()
    new_seen = dict(seen)
    entries = parse_feed()
    tickers = load_tickers()

    for row in entries:
        acc = row["accession"]
        if not acc or acc in new_seen:
            continue

        title_lower = row["title"].lower()
        if any(pat in title_lower for pat in SKIP_NAME_PATTERNS):
            new_seen[acc] = None
            continue

        if not row["items"]:
            continue

        ticker = find_ticker(row["title"], tickers)
        alert = (
            f"**{ticker}** | **{row['title']}** | Items: **{', '.join(row['items'])}**\n"
            f"Time: {row['updated']} | <{row['link']}>"
        )
        print(alert)
        send_discord(alert)
        new_seen[acc] = None
        save_seen(new_seen)
        time.sleep(0.25)

    save_seen(new_seen)


if __name__ == "__main__":
    check_market_wide()
