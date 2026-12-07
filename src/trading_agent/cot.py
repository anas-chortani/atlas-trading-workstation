"""CFTC futures-only positioning and point-in-time report vintages."""

from bisect import bisect_right
from calendar import month_name
from datetime import date, datetime, timedelta, timezone
from html import unescape
import json
import logging
import os
import re
from threading import Event, Thread
import time
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .storage import Store

LOG = logging.getLogger(__name__)
HOST = "https://publicreporting.cftc.gov"
SCHEDULE = "https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm"
DATASETS = {"TFF": "gpe5-46if", "Disaggregated": "72hh-3qpy"}
ENV_SETTINGS = {
    "COT_ENABLED", "COT_CONFLICT", "COT_UNAVAILABLE", "COT_STRATEGY_CONFLICTS",
    "COT_WINDOW_REPORTS", "COT_STALE_DAYS", "COT_POLL_SECONDS",
}
TFF = {
    "Leveraged Funds": ("lev_money_positions_long", "lev_money_positions_short"),
    "Asset Managers": ("asset_mgr_positions_long", "asset_mgr_positions_short"),
    "Dealers": ("dealer_positions_long_all", "dealer_positions_short_all"),
    "Other Reportables": ("other_rept_positions_long", "other_rept_positions_short"),
}
DISAGG = {
    "Managed Money": ("m_money_positions_long_all", "m_money_positions_short_all"),
    "Producers": ("prod_merc_positions_long", "prod_merc_positions_short"),
    "Swap Dealers": ("swap_positions_long_all", "swap__positions_short_all"),
    "Other Reportables": ("other_rept_positions_long", "other_rept_positions_short"),
}
MARKETS = {
    "EUR": ("TFF", "099741"), "GBP": ("TFF", "096742"), "JPY": ("TFF", "097741"),
    "CAD": ("TFF", "090741"), "CHF": ("TFF", "092741"), "AUD": ("TFF", "232741"),
    "NZD": ("TFF", "112741"), "DXY": ("TFF", "098662"), "BTC": ("TFF", "133741"),
    "XAU": ("Disaggregated", "088691"), "XAG": ("Disaggregated", "084691"),
    "WTI": ("Disaggregated", "067651"), "NG": ("Disaggregated", "023651"),
}


def market_for(symbol):
    symbol = symbol.upper().replace("/", "")
    if symbol in MARKETS:
        return symbol, 1
    if symbol.endswith("USD") and symbol[:-3] in MARKETS:
        return symbol[:-3], 1
    if symbol.startswith("USD") and symbol[3:] in {"JPY", "CAD", "CHF", "EUR", "GBP", "AUD", "NZD"}:
        return symbol[3:], -1
    if symbol == "USDX":
        return "DXY", 1
    return None, 1


def parse_row(family, raw):
    code = raw["cftc_contract_market_code"].strip()
    market = next((symbol for symbol, key in MARKETS.items() if key == (family, code)), None)
    position_date = date.fromisoformat(raw["report_date_as_yyyy_mm_dd"][:10])
    expected_id = f"{position_date:%y%m%d}{code}F"
    if market is None or raw.get("futonly_or_combined") != "FutOnly" or raw.get("id") != expected_id:
        raise ValueError("Unexpected CFTC instrument, date or report type.")
    oi = int(raw["open_interest_all"])
    columns = TFF if family == "TFF" else DISAGG
    categories = {name: [int(raw[long]), int(raw[short])] for name, (long, short) in columns.items()}
    if oi <= 0 or any(not 0 <= value <= oi for pair in categories.values() for value in pair):
        raise ValueError("Invalid CFTC positions or open interest.")
    return market, position_date.isoformat(), {
        "family": family, "contract_code": code, "open_interest": oi, "categories": categories,
        "source": f"{HOST}/resource/{DATASETS[family]}.json?id={expected_id}",
    }


def release_schedule(html):
    # The published calendar uses a year heading and month/day table rows.
    years = list(re.finditer(r"(20\d\d)(?:\s|&nbsp;)+Release Schedule", html, re.I))
    releases = set()
    for i, heading in enumerate(years):
        section = html[heading.end():years[i + 1].start() if i + 1 < len(years) else len(html)]
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", section, re.I | re.S):
            cells = [" ".join(unescape(re.sub(r"<[^>]*>", "", cell)).split()) for cell in
                     re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.I | re.S)]
            if not cells or cells[0] not in list(month_name)[1:]:
                continue
            month = list(month_name).index(cells[0])
            for cell in cells[1:]:
                for day in re.findall(r"\b\d{1,2}\b", cell):
                    releases.add(date(int(heading[1]), month, int(day)).isoformat())
    if not releases:
        raise ValueError("CFTC release schedule contained no recognizable dates.")
    return sorted(releases)


def fetch(url, previous=None):
    headers = {"User-Agent": "Atlas-COT/1.0"}
    if previous:
        headers.update(previous)
    try:
        with urlopen(Request(url, headers=headers), timeout=15) as response:
            validators = {}
            for source, target in (("ETag", "If-None-Match"), ("Last-Modified", "If-Modified-Since")):
                if response.headers.get(source):
                    validators[target] = response.headers[source]
            return response.read(12_000_000), validators
    except HTTPError as exc:
        if exc.code == 304:
            return None, previous
        raise


class COT:
    def __init__(self, store, *, enabled=None, transport=fetch):
        self.store = store
        self.enabled = os.getenv("COT_ENABLED", "0") == "1" if enabled is None else enabled
        self.policy = os.getenv("COT_CONFLICT", "observe")
        self.unavailable = os.getenv("COT_UNAVAILABLE", "observe")
        self.strategy_policies = json.loads(os.getenv("COT_STRATEGY_CONFLICTS", "{}")) if self.enabled else {}
        if self.enabled and (not isinstance(self.strategy_policies, dict) or
                             any(v not in ("observe", "block") for v in
                                 [self.policy, self.unavailable, *self.strategy_policies.values()])):
            raise ValueError("COT policies must be observe or block.")
        self.window = int(os.getenv("COT_WINDOW_REPORTS", "52")) if self.enabled else 52
        self.stale_days = int(os.getenv("COT_STALE_DAYS", "10")) if self.enabled else 10
        self.poll = int(os.getenv("COT_POLL_SECONDS", "1800")) if self.enabled else 1800
        if self.window < 4 or self.stale_days < 1 or self.poll < 300:
            raise ValueError("COT requires a window of at least 4 reports, positive stale days and polling of at least 300 seconds.")
        self.transport = transport
        self.shutdown = Event()
        self.thread = None
        if self.enabled:
            self.prepare()

    def prepare(self):
        with self.store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS cot_reports (
                market TEXT NOT NULL, position_date TEXT NOT NULL,
                available_at REAL NOT NULL, publication_at REAL, payload TEXT NOT NULL,
                PRIMARY KEY (market, position_date, available_at))""")

    def ingest(self, family, rows, *, observed_at, publication_at=None):
        if publication_at is not None and not publication_at <= observed_at:
            raise ValueError("A COT vintage cannot be published after observation.")
        available_at = observed_at if publication_at is None else publication_at
        version_date = datetime.fromtimestamp(available_at, timezone.utc).date().isoformat()
        parsed = {}
        for raw in rows:
            market, position_date, report = parse_row(family, raw)
            payload = json.dumps(report, sort_keys=True)
            if position_date >= version_date:
                raise ValueError("COT data must be public after its position date.")
            key = market, position_date
            if key in parsed and parsed[key] != payload:
                raise ValueError("Conflicting records in one CFTC response.")
            parsed[key] = payload
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for (market, position_date), payload in parsed.items():
                latest = db.execute(
                    """SELECT available_at, payload FROM cot_reports
                       WHERE market=? AND position_date=? AND available_at<=?
                       ORDER BY available_at DESC LIMIT 1""",
                    (market, position_date, available_at)).fetchone()
                if latest and latest[0] == available_at and latest[1] != payload:
                    raise ValueError("Conflicting vintages at the same publication time.")
                if not latest or latest[1] != payload:
                    db.execute("INSERT INTO cot_reports VALUES (?,?,?,?,?)",
                               (market, position_date, available_at, publication_at, payload))

    def refresh(self, *, since=None):
        today = datetime.now(timezone.utc).date()
        last_full = self.store.get("cot_last_history_refresh", 0)
        full = since is not None or time.time() - last_full >= 7 * 86400
        if since is None:
            if full:
                since = date((today - timedelta(days=self.window * 8 + 30)).year, 1, 1)
            else:
                since = today - timedelta(days=21 + today.weekday())
        success = True
        for family, dataset in DATASETS.items():
            try:
                codes = [code for kind, code in MARKETS.values() if kind == family]
                # Fetch history in bounded yearly batches, using stable identifiers.
                start = since
                while start <= today:
                    end = date(start.year + 1, 1, 1)
                    where = ("cftc_contract_market_code in (" + ",".join(f"'{code}'" for code in codes)
                             + f") AND report_date_as_yyyy_mm_dd >= '{start}' AND report_date_as_yyyy_mm_dd < '{end}'")
                    query = urlencode({"$where": where, "$order": "report_date_as_yyyy_mm_dd DESC,id", "$limit": 4000})
                    key = f"cot_http:{family}:{start}:{end}"
                    body, validators = self.transport(f"{HOST}/resource/{dataset}.json?{query}", self.store.get(key))
                    if body is not None:
                        rows = json.loads(body)
                        if not isinstance(rows, list) or not rows or len(rows) >= 4000:
                            raise ValueError("Empty, invalid or truncated CFTC response.")
                        self.ingest(family, rows, observed_at=time.time())
                        self.store.put(key, validators)
                    start = end
            except (OSError, ValueError, KeyError, TypeError) as exc:
                success = False
                LOG.warning("COT %s refresh failed: %s", family, exc)
        if full and success:
            self.store.put("cot_last_history_refresh", time.time())
        if not self.store.get("cot_release_dates") or self.store.get("cot_schedule_checked") != today.isoformat():
            try:
                body, validators = self.transport(SCHEDULE, self.store.get("cot_schedule_http"))
                if body is not None:
                    self.store.put("cot_release_dates", release_schedule(body.decode("utf-8")))
                    self.store.put("cot_schedule_http", validators)
                self.store.put("cot_schedule_checked", today.isoformat())
            except (OSError, ValueError) as exc:
                LOG.warning("COT release schedule refresh failed: %s", exc)
        history = self.snapshot()
        for symbol in MARKETS:
            context = history.context(symbol)
            if context["freshness"] != "VALID":
                LOG.warning("COT %s: %s", symbol, context["freshness"])
        return success

    def _loop(self):
        while not self.shutdown.is_set():
            try:
                self.refresh()
            except Exception:
                LOG.exception("COT updater failed")
            self.shutdown.wait(self.poll)

    def start(self):
        if self.enabled and self.thread is None:
            self.thread = Thread(target=self._loop, name="cftc-cot", daemon=True)
            self.thread.start()

    def stop(self):
        self.shutdown.set()

    def snapshot(self, *, historical=False):
        with self.store.connect() as db:
            rows = db.execute("SELECT * FROM cot_reports ORDER BY market, available_at, position_date").fetchall()
        releases = [] if historical else self.store.get("cot_release_dates", [])
        return COTHistory(rows, self.window, self.stale_days, releases)

    def context(self, symbol, side="WAIT", as_of=None):
        return self.snapshot().context(symbol, side, as_of)

    def blocks(self, context, strategy=None):
        if context["technical_signal"] not in {"BUY", "SELL"} or not context["supported"]:
            return False
        if context["freshness"] != "VALID" or context["agreement"] == "UNAVAILABLE":
            return self.unavailable == "block"
        return self.strategy_policies.get(strategy, self.policy) == "block" and context["agreement"] == "DISAGREEMENT"


class COTHistory:
    def __init__(self, rows, window, stale_days, releases):
        self.window, self.stale_days, self.releases = window, stale_days, releases
        self.markets = {}
        for market, position_date, available, published, payload in rows:
            dates = self.markets.setdefault(market, {})
            times, versions = dates.setdefault(position_date, ([], []))
            times.append(available)
            versions.append((available, published, json.loads(payload)))
        self.dates = {market: sorted(dates, reverse=True) for market, dates in self.markets.items()}
        self.boundaries = {market: sorted({t for times, _ in dates.values() for t in times})
                           for market, dates in self.markets.items()}
        self.cache = {}

    def context(self, symbol, side="WAIT", as_of=None, *, history=True):
        as_of = time.time() if as_of is None else as_of
        market, orientation = market_for(symbol)
        day = int(as_of // 86400)
        key = (symbol, side, day, bisect_right(self.boundaries.get(market, []), as_of), history)
        if key not in self.cache:
            self.cache[key] = self._context(symbol, side, as_of, market, orientation, history)
        return self.cache[key]

    def _context(self, symbol, side, as_of, market, orientation, history):
        context = {"instrument": symbol, "market": market, "supported": market is not None,
                   "technical_signal": side, "freshness": "MISSING", "classification": "INSUFFICIENT DATA",
                   "agreement": "NO TECHNICAL ENTRY" if side not in {"BUY", "SELL"} else "UNAVAILABLE",
                   "explanation": "No available CFTC report for this market at the decision time."}
        now = datetime.fromtimestamp(as_of, timezone.utc)
        dates = self.markets.get(market, {})
        visible = []
        for position_date in self.dates.get(market, []):
            times, versions = dates[position_date]
            index = bisect_right(times, as_of) - 1
            if index >= 0:
                visible.append((position_date, *versions[index]))
                if len(visible) >= self.window:
                    break
        if not visible:
            return context
        position_date, available, published, current = visible[0]
        category = next(iter(TFF if current["family"] == "TFF" else DISAGG))
        # Date-granular schedule is tentative; allow one full UTC day for publication/ingestion.
        last_known_release = next((release for release in self.releases if release > position_date), None)
        overdue = last_known_release is not None and any(
            last_known_release < release <= (now.date() - timedelta(days=1)).isoformat()
            for release in self.releases)
        over_age = (now.date() - date.fromisoformat(position_date)).days > self.stale_days
        stale = over_age or overdue
        oi = current["open_interest"]
        previous = visible[1][3] if len(visible) > 1 else None
        categories = {}
        for name, (long, short) in current["categories"].items():
            old = previous["categories"][name] if previous else None
            categories[name] = {"long": long, "short": short, "net": long - short,
                                "net_pct_oi": 100 * (long - short) / oi,
                                "change_long": long - old[0] if old else None,
                                "change_short": short - old[1] if old else None,
                                "change_net": long - short - (old[0] - old[1]) if old else None}
        main = categories[category]
        net, change = main["net"], main["change_net"]
        direction = "BULLISH" if main["net_pct_oi"] > 1 else "BEARISH" if main["net_pct_oi"] < -1 else "NEUTRAL"
        momentum = "Unchanged" if change == 0 else "Insufficient history"
        if change and net:
            momentum = ("Strengthening" if net * change > 0 else "Weakening") + (" bullish exposure" if net > 0 else " bearish exposure")
        elif change:
            momentum = "Moved to flat exposure"
        series = []
        for day, _, _, record in reversed(visible):
            long, short = record["categories"][category]
            series.append({"position_date": day, "net_pct_oi": 100 * (long - short) / record["open_interest"]})
        level = main["net_pct_oi"]
        values = [row["net_pct_oi"] for row in series]
        percentile = (100 * (sum(v < level for v in values) + .5 * values.count(level)) / len(values)
                      if len(values) >= 4 else None)
        crowding = ("HIGH" if percentile is not None and percentile >= 90 else
                    "LOW" if percentile is not None and percentile <= 10 else
                    "TYPICAL" if percentile is not None else "INSUFFICIENT DATA")
        pair_bias = (change or 0) * orientation
        pair_direction = direction
        if orientation == -1 and direction != "NEUTRAL":
            pair_direction = "BEARISH" if direction == "BULLISH" else "BULLISH"
        if side in {"BUY", "SELL"} and not stale:
            context["agreement"] = (
                ("SUPPORTS" if pair_bias * (1 if side == "BUY" else -1) > 0 else "DISAGREEMENT")
                if pair_bias else "UNAVAILABLE" if change is None else "NEUTRAL")
        context.update({
            "position_date": position_date, "publication_at": published, "available_at": available,
            "previous_position_date": visible[1][0] if previous is not None else None,
            "publication_basis": "VERIFIED VINTAGE" if published is not None else "FIRST OBSERVED",
            "source": current["source"], "report_family": current["family"], "category": category,
            **main, "open_interest": oi, "open_interest_change": oi - previous["open_interest"] if previous else None,
            "categories": categories, "percentile": percentile, "crowding": crowding,
            "classification": f"{direction} POSITIONING" if direction != "NEUTRAL" else "NEUTRAL / MIXED POSITIONING",
            "momentum": momentum, "pair_orientation": orientation, "pair_positioning": pair_direction,
            "pair_net_change": change * orientation if change is not None else None,
            "freshness": "STALE" if stale else "VALID",
            "freshness_reason": ("Position date exceeds the configured age limit." if over_age else
                                 "A newer report is expected under the official release schedule." if overdue else None),
            "sample_count": len(values),
            "explanation": f"{category} net {net:+,} contracts ({level:+.2f}% of open interest). "
                           f"{momentum}. Technical agreement uses report-to-report net change in pair direction."
                           + (" The futures direction is inverted for this pair." if orientation == -1 else ""),
        })
        if history:
            context["history"] = series
        return context


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="data/workspace.sqlite3")
    commands = parser.add_subparsers(dest="command", required=True)
    update = commands.add_parser("refresh")
    update.add_argument("--since", type=date.fromisoformat)
    vintage = commands.add_parser("import-vintage")
    vintage.add_argument("family", choices=DATASETS)
    vintage.add_argument("file", type=argparse.FileType("r", encoding="utf-8"))
    vintage.add_argument("publication_at", help="Verified timezone-aware ISO 8601 timestamp for this exact file version.")
    show = commands.add_parser("show")
    show.add_argument("symbol")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    cot = COT(Store(args.database), enabled=True)
    if args.command == "refresh":
        return 0 if cot.refresh(since=args.since) else 1
    elif args.command == "import-vintage":
        publication = datetime.fromisoformat(args.publication_at)
        if publication.tzinfo is None:
            parser.error("publication_at must include a UTC offset.")
        cot.ingest(args.family, json.load(args.file), observed_at=time.time(), publication_at=publication.timestamp())
    else:
        print(json.dumps(cot.context(args.symbol), indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
