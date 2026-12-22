import gzip
import json
import os
import time
import urllib.request

TARGET_ITEMS = {"1.01", "2.01", "2.02", "8.01"}
WATCHLIST = ["AAPL", "NVDA", "TSLA", "INFQ"]  # Swap in your tickers
STATE_FILE = "seen_8k_accessions.json"
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "")  # Optional
USER_AGENT = "CatalystScanner/1.0 (leonardopazvega@gmail.com)"

SEC_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept-Encoding": "gzip, deflate",
}


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=SEC_HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))


def get_ticker_to_cik() -> dict[str, str]:
    data = fetch_json("https://www.sec.gov/files/company_tickers.json")
    mapping = {}
    for row in data.values():
        ticker = row["ticker"].upper()
        cik_10 = str(row["cik_str"]).zfill(10)
        mapping[ticker] = cik_10
    return mapping


def load_seen() -> set[str]:
    if not os.path.exists(STATE_FILE):
        return set()
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        return set(json.load(f))


def save_seen(seen: set[str]) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, indent=2)


def send_discord(message: str) -> None:
    if not DISCORD_WEBHOOK_URL:
        return
    payload = json.dumps({"content": message}).encode("utf-8")
    req = urllib.request.Request(
        DISCORD_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15):
        pass


def check_watchlist() -> None:
    ticker_map = get_ticker_to_cik()
    time.sleep(0.2)
    seen = load_seen()
    new_seen = set(seen)

    for raw_ticker in WATCHLIST:
        ticker = raw_ticker.upper()
        cik_10 = ticker_map.get(ticker)
        if not cik_10:
            print(f"[skip] Ticker not found: {ticker}")
            continue

        sub = fetch_json(f"https://data.sec.gov/submissions/CIK{cik_10}.json")
        recent = sub["filings"]["recent"]
        company_name = sub.get("name", ticker)

        for i, form in enumerate(recent["form"]):
            if form not in ("8-K", "8-K/A"):
                continue

            accession = recent["accessionNumber"][i]
            if accession in seen:
                continue

            items = {str(x).strip() for x in recent["items"][i]}
            matched = sorted(items & TARGET_ITEMS)
            if not matched:
                continue

            filing_date = recent["filingDate"][i]
            primary_doc = recent["primaryDocument"][i]
            cik_no_zeros = str(int(cik_10))
            acc_no_dashes = accession.replace("-", "")
            url = f"https://www.sec.gov/Archives/edgar/data/{cik_no_zeros}/{acc_no_dashes}/{primary_doc}"

            alert = (
                f"**{ticker}** ({company_name}) | `{form}` | Items: **{', '.join(matched)}**\n"
                f"Date: {filing_date} | <{url}>"
            )
            print(alert)
            send_discord(alert)
            new_seen.add(accession)

        time.sleep(0.2)

    save_seen(new_seen)


if __name__ == "__main__":
    check_watchlist()