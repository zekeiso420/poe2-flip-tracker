#!/usr/bin/env python3
"""
PoE2 Currency Exchange flip tracker.

Pulls GGG's official hourly Currency Exchange digests (public, no auth):
    https://web.poecdn.com/api/currency-exchange/poe2/<hour>
and ranks trades by how much profit they would have made at the prices that
actually cleared on the exchange.

Signals
  1. Loops (triangular arbitrage): A -> B -> C -> A where the three pairs'
     cleared prices don't agree, e.g. buy Omen X with Chaos, sell it for
     Divines, turn the Divines back into Chaos. Ranked by margin, liquidity
     and how many of the last N hours the gap was open (persistence).
     "Hub routes" are the simple case: buy an item with Exalts, sell it for
     Divines (or Chaos), convert back. Loops above --max-margin are listed
     separately as lowball/misprice fishing: real fills, but thin and erratic.
  2. Dips: items trading well below their lookback median on solid volume
     (buy-and-wait swing trades).

Prices are hourly volume-weighted averages (VWAP = units of B traded / units of
A traded). They are not the live order book: confirm in game before placing
orders. GGG data lags ~1-2 hours.

Usage
  python3 poe2_flip_tracker.py                      # one run, writes report
  python3 poe2_flip_tracker.py --watch              # re-run every new hour
  python3 poe2_flip_tracker.py --webhook URL        # post top deals to Discord
  python3 poe2_flip_tracker.py --help

Only the standard library is required.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

GGG_URL = "https://web.poecdn.com/api/currency-exchange/poe2/{hour}"
NAMES_URL = "https://repoe-fork.github.io/poe2/base_items.min.json"
USER_AGENT = "poe2-flip-tracker/1.0 (personal use; set --contact)"

DIVINE = "Metadata/Items/Currency/CurrencyModValues"
EXALTED = "Metadata/Items/Currency/CurrencyAddModToRare"
CHAOS = "Metadata/Items/Currency/CurrencyRerollRare"
HUBS = {DIVINE: "Divine Orb", EXALTED: "Exalted Orb", CHAOS: "Chaos Orb"}

CATEGORY = {
    "StackableCurrency": "Currency",
    "SoulCore": "Runes & Soul Cores",
    "Support Skill Gem": "Lineage Gems",
    "Omen": "Omens",
    "UncutSkillGemStackable": "Uncut Gems",
    "UncutReservationGemStackable": "Uncut Gems",
    "UncutSupportGemStackable": "Uncut Gems",
    "PinnacleKeyStackable": "Fragments",
    "MapFragment": "Fragments",
    "VaultKey": "Fragments",
    "Breachstone": "Fragments",
}


# --------------------------------------------------------------------------- #
# Fetching and caching
# --------------------------------------------------------------------------- #
class Fetcher:
    def __init__(self, cache_dir: Path, contact: str, pause: float = 1.0):
        self.cache = cache_dir
        self.cache.mkdir(parents=True, exist_ok=True)
        self.ua = USER_AGENT.replace("set --contact", contact) if contact else USER_AGENT
        self.pause = pause
        self._last = 0.0

    def get(self, url: str, timeout: int = 60) -> dict | list:
        wait = self.pause - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers={"User-Agent": self.ua, "Accept": "application/json"})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    self._last = time.time()
                    return json.loads(r.read().decode("utf-8"))
            except (urllib.error.URLError, TimeoutError) as e:
                if isinstance(e, urllib.error.HTTPError) and e.code < 500:
                    raise
                if attempt == 2:
                    raise
                time.sleep(3 * (attempt + 1))
                print(f"  retry {url}: {e}", file=sys.stderr)
        raise RuntimeError("unreachable")

    def names(self, max_age_days: float = 7) -> dict[str, dict]:
        path = self.cache / "base_items.json"
        if not path.exists() or time.time() - path.stat().st_mtime > max_age_days * 86400:
            print("Downloading item names ...", file=sys.stderr)
            data = self.get(NAMES_URL, timeout=120)
            slim = {k: {"name": v.get("name", k.rsplit("/", 1)[-1]), "cls": v.get("item_class", "")}
                    for k, v in data.items()}
            path.write_text(json.dumps(slim))
        return json.loads(path.read_text())

    def hour(self, hour: int, league: str | None) -> dict | None:
        """Return the digest for `hour` (unix ts on the hour), or None if not published yet.

        Published hours never change, so they are cached on disk (league-filtered)."""
        path = self.cache / "hours" / f"{hour}.json"
        if path.exists():
            return json.loads(path.read_text())
        try:
            data = self.get(GGG_URL.format(hour=hour))
        except urllib.error.HTTPError as e:
            if e.code == 404:                         # hour not published yet
                return None
            raise
        if data.get("next_change_id") == hour:       # end of stream: hour not out yet
            return None
        markets = data.get("markets", [])
        if league:
            markets = [m for m in markets if m.get("league") == league]
        digest = {"hour": hour, "markets": markets, "leagues": sorted({m["league"] for m in data.get("markets", [])})}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(digest))
        return digest


def latest_hours(f: Fetcher, league: str, lookback: int) -> list[dict]:
    """Walk forward from (now - lookback - 3h) and collect every published hour."""
    now_h = int(time.time()) // 3600 * 3600
    start = now_h - (lookback + 3) * 3600
    out = []
    h = start
    while h <= now_h:
        d = f.hour(h, league)
        if d is None:
            break
        if d["markets"]:
            out.append(d)
        h += 3600
    return out[-lookback:]


# --------------------------------------------------------------------------- #
# Market model
# --------------------------------------------------------------------------- #
@dataclass
class Pair:
    a: str
    b: str
    vol_a: float = 0.0          # units of a traded
    vol_b: float = 0.0          # units of b traded
    stock_a: float = 0.0        # depth on the book (highest_stock, latest hour)
    stock_b: float = 0.0
    hours: int = 0
    ratios: list = field(default_factory=list)   # [(lowest_ratio, highest_ratio)] per hour

    def band(self, src: str, dst: str) -> tuple[float, float] | None:
        """Median hourly low/high of units of dst per 1 src (GGG's min/max ratios include misclicks)."""
        lows, highs = [], []
        for lo, hi in self.ratios:
            vals = []
            for r in (lo, hi):
                s_, d_ = r.get(src, 0), r.get(dst, 0)
                if s_ > 0 and d_ > 0:
                    vals.append(d_ / s_)
            if len(vals) == 2:
                lows.append(min(vals))
                highs.append(max(vals))
        if not lows:
            return None
        return statistics.median(lows), statistics.median(highs)

    def rate(self, src: str, dst: str) -> float:
        """Units of dst received per 1 src, at VWAP."""
        if self.vol_a <= 0 or self.vol_b <= 0:
            return 0.0
        if (src, dst) == (self.a, self.b):
            return self.vol_b / self.vol_a
        if (src, dst) == (self.b, self.a):
            return self.vol_a / self.vol_b
        raise KeyError((src, dst))


def build_pairs(hours: list[dict]) -> dict[frozenset, Pair]:
    pairs: dict[frozenset, Pair] = {}
    for d in hours:
        for m in d["markets"]:
            a, b = m["market_pair"]
            va = m["volume_traded"].get(a, 0)
            vb = m["volume_traded"].get(b, 0)
            if va <= 0 or vb <= 0:
                continue
            key = frozenset((a, b))
            p = pairs.get(key)
            if p is None:
                p = pairs[key] = Pair(a, b)
            if p.a != a:                      # keep orientation consistent
                va, vb = vb, va
            p.vol_a += va
            p.vol_b += vb
            p.stock_a = m.get("highest_stock", {}).get(p.a, 0)
            p.stock_b = m.get("highest_stock", {}).get(p.b, 0)
            p.hours += 1
            p.ratios.append((m.get("lowest_ratio", {}), m.get("highest_ratio", {})))
    return pairs


def value_in_divine(pairs: dict[frozenset, Pair]) -> dict[str, float]:
    """Divine value of every item, volume-weighted across its hub markets."""
    val = {DIVINE: 1.0}
    for hub in (EXALTED, CHAOS):
        p = pairs.get(frozenset((hub, DIVINE)))
        if p:
            val[hub] = p.rate(hub, DIVINE)
    acc: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for p in pairs.values():
        for item, hub in ((p.a, p.b), (p.b, p.a)):
            if hub in val and item not in HUBS:
                price_div = p.rate(item, hub) * val[hub]
                hub_vol = (p.vol_b if hub == p.b else p.vol_a) * val[hub]   # divine-equivalent flow
                acc[item].append((price_div, hub_vol))
    for item, obs in acc.items():
        w = sum(v for _, v in obs)
        if w > 0:
            val[item] = sum(pr * v for pr, v in obs) / w
    return val


def flow_div(p: Pair, val: dict[str, float]) -> float:
    """Divine-equivalent value that moved through a pair."""
    if p.a in val:
        return p.vol_a * val[p.a]
    if p.b in val:
        return p.vol_b * val[p.b]
    return 0.0


# --------------------------------------------------------------------------- #
# Signals
# --------------------------------------------------------------------------- #
@dataclass
class Loop:
    path: list[str]                 # [A, B, C] meaning A->B->C->A
    margin: float                   # product - 1, at window VWAP
    min_flow: float                 # smallest leg flow, divine/hour
    persistence: float = 0.0        # share of lookback hours the loop was profitable
    hourly_margins: list = field(default_factory=list)
    legs: list = field(default_factory=list)

    @property
    def score(self) -> float:
        return self.margin * math.sqrt(max(self.min_flow, 0)) * (0.25 + 0.75 * self.persistence)


def find_loops(pairs, val, min_flow, min_margin, hours_n) -> list[Loop]:
    adj: dict[str, set[str]] = defaultdict(set)
    liquid = {}
    need_hours = max(1, math.ceil(hours_n * 2 / 3))
    for k, p in pairs.items():
        f = flow_div(p, val) / max(hours_n, 1)
        if f >= min_flow and p.hours >= need_hours:
            adj[p.a].add(p.b)
            adj[p.b].add(p.a)
            liquid[k] = f
    loops = []
    seen = set()
    for a in adj:
        for b, c in combinations(sorted(adj[a]), 2):
            if c not in adj[b]:
                continue
            tri = frozenset((a, b, c))
            if tri in seen:
                continue
            seen.add(tri)
            for path in ((a, b, c), (a, c, b)):
                prod = 1.0
                for x, y in zip(path, path[1:] + path[:1]):
                    prod *= pairs[frozenset((x, y))].rate(x, y)
                if prod - 1 >= min_margin:
                    legs_f = [liquid[frozenset((x, y))] for x, y in zip(path, path[1:] + path[:1])]
                    # start the loop at a hub if possible, so it reads naturally
                    pl = list(path)
                    for h in (DIVINE, EXALTED, CHAOS):
                        if h in pl:
                            i = pl.index(h)
                            pl = pl[i:] + pl[:i]
                            break
                    loops.append(Loop(pl, prod - 1, min(legs_f)))
    return loops


def loop_history(loop: Loop, hourly_pairs: list[dict], min_margin: float) -> None:
    """Per-hour margin of a loop, to measure how persistent the gap is."""
    margins = []
    for hp in hourly_pairs:
        prod = 1.0
        ok = True
        for x, y in zip(loop.path, loop.path[1:] + loop.path[:1]):
            p = hp.get(frozenset((x, y)))
            if not p:
                ok = False
                break
            prod *= p.rate(x, y)
        margins.append(round(prod - 1, 4) if ok else None)
    loop.hourly_margins = margins
    seen = [m for m in margins if m is not None]
    loop.persistence = sum(1 for m in seen if m >= min_margin) / len(margins) if margins else 0.0


@dataclass
class Dip:
    item: str
    now: float          # divine value, recent window
    median: float       # divine value, lookback median of hourly values
    change: float
    flow: float
    spark: list


def find_dips(hours, hourly_pairs, window, min_flow, threshold) -> list[Dip]:
    per_hour = [value_in_divine(hp) for hp in hourly_pairs]
    recent = build_pairs(hours[-window:])
    v_now = value_in_divine(recent)
    flows = defaultdict(float)
    for p in recent.values():
        f = flow_div(p, v_now) / max(window, 1)
        flows[p.a] += f
        flows[p.b] += f
    out = []
    for it, now in v_now.items():
        if it in HUBS or flows[it] < min_flow:
            continue
        series = [h.get(it) for h in per_hour]
        vals = [x for x in series if x]
        if len(vals) < max(6, len(hours) // 2):
            continue
        med = statistics.median(vals)
        ch = now / med - 1
        if ch <= -threshold:
            out.append(Dip(it, now, med, ch, flows[it], [round(x, 6) if x else None for x in series]))
    return out


# --------------------------------------------------------------------------- #
# Formatting helpers
# --------------------------------------------------------------------------- #
def fmt_price(x: float) -> str:
    if x >= 100:
        return f"{x:,.0f}"
    if x >= 10:
        return f"{x:.1f}"
    if x >= 1:
        return f"{x:.2f}"
    return f"{x:.3g}"


def human_rate(units_dst_per_src: float, src: str, dst: str, nm) -> str:
    """'1 A = 3.2 B' or '25 A = 1 B', whichever reads better."""
    r = units_dst_per_src
    if r >= 1:
        return f"1 {nm(src)} → {fmt_price(r)} {nm(dst)}"
    return f"{fmt_price(1 / r)} {nm(src)} → 1 {nm(dst)}"


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #
def run(args) -> dict:
    f = Fetcher(Path(args.cache), args.contact)
    names = f.names()

    def nm(i: str) -> str:
        return names.get(i, {}).get("name") or i.rsplit("/", 1)[-1]

    def cat(i: str) -> str:
        return CATEGORY.get(names.get(i, {}).get("cls", ""), "Other")

    hours = latest_hours(f, args.league, args.lookback)
    if not hours:
        raise SystemExit(f"No exchange data found for league {args.league!r}.")
    window = hours[-args.window:]
    wp = build_pairs(window)
    val = value_in_divine(wp)
    n = len(window)
    hourly_pairs = [build_pairs([d]) for d in hours]
    ex_per_div = 1 / val[EXALTED] if EXALTED in val else None
    ch_per_div = 1 / val[CHAOS] if CHAOS in val else None

    def unit(div_value: float) -> str:
        """Express a divine amount the way players think about it."""
        if div_value >= 1 or not ex_per_div:
            return f"{fmt_price(div_value)} div"
        return f"{fmt_price(div_value * ex_per_div)} ex"


    loops = find_loops(wp, val, args.min_flow, args.min_margin, n)
    for lp in loops:
        loop_history(lp, hourly_pairs, args.min_margin)
        lp.legs = []
        for x, y in zip(lp.path, lp.path[1:] + lp.path[:1]):
            pr = wp[frozenset((x, y))]
            src_units = (pr.vol_a if x == pr.a else pr.vol_b) / n
            leg = {"text": human_rate(pr.rate(x, y), x, y, nm),
                   "flow": unit(flow_div(pr, val) / n),
                   "from": nm(x), "to": nm(y),
                   "rate": pr.rate(x, y),               # units of `to` per 1 `from`, at VWAP
                   "from_per_hour": round(src_units, 3)}
            b = pr.band(x, y)
            if b:
                if pr.rate(x, y) >= 1:       # read as "dst per 1 src"
                    leg["band"] = f"{fmt_price(b[0])}–{fmt_price(b[1])} {nm(y)} per {nm(x)}"
                else:                        # read as "src per 1 dst"
                    leg["band"] = f"{fmt_price(1 / b[1])}–{fmt_price(1 / b[0])} {nm(x)} per {nm(y)}"
            lp.legs.append(leg)
    loops = [lp for lp in loops if lp.persistence >= args.min_persistence]
    loops.sort(key=lambda lp: lp.score, reverse=True)
    steady = [lp for lp in loops if lp.margin <= args.max_margin]
    lowball = [lp for lp in loops if lp.margin > args.max_margin]

    dips = sorted(find_dips(hours, hourly_pairs, args.window, args.min_flow, args.dip),
                  key=lambda d: d.change)

    def loop_row(lp: Loop) -> dict:
        hubs_in = sum(1 for x in lp.path if x in HUBS)
        return {
            "path": [nm(x) for x in lp.path],
            "kind": "Hub route" if hubs_in >= 2 else "Cross-item loop",
            "categories": sorted({cat(x) for x in lp.path if x not in HUBS}) or ["Currency"],
            "legs": lp.legs,
            "margin": round(lp.margin, 4),
            "flow_div_per_hour": round(lp.min_flow, 3),
            "flow_label": unit(lp.min_flow),
            "persistence": round(lp.persistence, 3),
            "hourly_margins": lp.hourly_margins,
            "score": round(lp.score, 4),
        }

    report = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "league": args.league,
        "data_through": datetime.fromtimestamp(hours[-1]["hour"] + 3600, timezone.utc).isoformat(timespec="minutes"),
        "hour_labels": [datetime.fromtimestamp(d["hour"], timezone.utc).strftime("%H:00") for d in hours],
        "hours_loaded": len(hours),
        "window_hours": n,
        "settings": {k: getattr(args, k) for k in
                     ("min_flow", "min_margin", "max_margin", "min_persistence", "dip", "lookback", "window")},
        "rates": {"exalted_per_divine": ex_per_div, "chaos_per_divine": ch_per_div},
        "values": {nm(k): round(v, 8) for k, v in sorted(val.items(), key=lambda kv: nm(kv[0]))},
        "loops": [loop_row(lp) for lp in steady[: args.top]],
        "lowball": [loop_row(lp) for lp in lowball[: args.top]],
        "dips": [{
            "item": nm(d.item),
            "category": cat(d.item),
            "now_div": d.now,
            "now_label": unit(d.now),
            "median_label": unit(d.median),
            "change": round(d.change, 4),
            "flow_div_per_hour": round(d.flow, 3),
            "flow_label": unit(d.flow),
            "spark": d.spark,
        } for d in dips[: args.top]],
    }
    return report


def print_report(r: dict, top: int = 10) -> None:
    print(f"\nPoE2 exchange — {r['league']} — data through {r['data_through']} "
          f"({r['window_hours']}h window, {r['hours_loaded']}h history)")
    rt = r["rates"]
    if rt["exalted_per_divine"]:
        print(f"1 Divine ≈ {rt['exalted_per_divine']:.1f} Exalted ≈ {rt['chaos_per_divine']:.2f} Chaos\n")
    print("TOP LOOPS (start and end with the same currency)")
    for i, lp in enumerate(r["loops"][:top], 1):
        print(f"{i:>2}. +{lp['margin']*100:5.1f}%  open {lp['persistence']*100:3.0f}% of hours  "
              f"flow {lp['flow_label']}/h  [{lp['kind']}]  "
              + " → ".join(lp["path"] + [lp["path"][0]]))
        for leg in lp["legs"]:
            print(f"        {leg['text']}   (typical hourly range {leg.get('band', 'n/a')})")
    print("\nLOWBALL / MISPRICE FISHING (huge gaps, thin fills)")
    for i, lp in enumerate(r["lowball"][:5], 1):
        print(f"{i:>2}. +{lp['margin']*100:5.0f}%  open {lp['persistence']*100:3.0f}%  "
              + " → ".join(lp["path"] + [lp["path"][0]]))
    print("\nDIPS (below lookback median)")
    for i, d in enumerate(r["dips"][:top], 1):
        print(f"{i:>2}. {d['change']*100:6.1f}%  {d['item']}: now {d['now_label']} vs median {d['median_label']}  flow/h ≈ {d['flow_div_per_hour']:.2f} div")


def post_discord(webhook: str, r: dict, top: int = 5) -> None:
    lines = [f"**PoE2 exchange deals — {r['league']}** (data through {r['data_through'][11:16]} UTC)"]
    for lp in r["loops"][:top]:
        lines.append(f"🔁 **+{lp['margin']*100:.1f}%** · {' → '.join(lp['path'] + [lp['path'][0]])} · "
                     f"open {lp['persistence']*100:.0f}% of hrs · {lp['flow_label']}/h")
    for d in r["dips"][:3]:
        lines.append(f"📉 **{d['change']*100:.0f}%** · {d['item']} now {d['now_label']} (median {d['median_label']})")
    body = json.dumps({"content": "\n".join(lines)[:1990]}).encode()
    req = urllib.request.Request(webhook, data=body, headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    urllib.request.urlopen(req, timeout=30).read()


def write_html(r: dict, path: Path) -> None:
    tpl = (Path(__file__).with_name("dashboard_template.html")).read_text(encoding="utf-8")
    tpl = tpl.replace("/*__SCAN__*/", Path(__file__).with_name("scan.js").read_text(encoding="utf-8"))
    data = json.dumps(r).replace("</", "<\\/")
    path.write_text(tpl.replace("/*__DATA__*/null", data), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--league", default="Conquerors of Wraeclast")
    ap.add_argument("--lookback", type=int, default=24, help="hours of history to load (persistence, dips)")
    ap.add_argument("--window", type=int, default=3, help="recent hours used for current prices")
    ap.add_argument("--min-flow", type=float, default=2.0,
                    help="minimum divine-equivalent traded per hour on every leg")
    ap.add_argument("--min-margin", type=float, default=0.03, help="minimum profit, 0.03 = 3%%")
    ap.add_argument("--max-margin", type=float, default=1.0,
                    help="loops above this margin (1.0 = 100%%) are listed as lowball/misprice fishing")
    ap.add_argument("--min-persistence", type=float, default=0.5,
                    help="loop must have been profitable in this share of lookback hours")
    ap.add_argument("--dip", type=float, default=0.15, help="flag items this far below median, 0.15 = 15%%")
    ap.add_argument("--top", type=int, default=150)
    ap.add_argument("--out", default="out", help="folder for report.json and dashboard.html")
    ap.add_argument("--cache", default=".cache")
    ap.add_argument("--contact", default="", help="your contact (Discord/email) for the User-Agent")
    ap.add_argument("--webhook", default=os.environ.get("POE2_FLIP_WEBHOOK", ""), help="Discord webhook URL")
    ap.add_argument("--watch", action="store_true", help="keep running; refresh after each new hourly digest")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    last_through = None
    while True:
        r = run(args)
        if r["data_through"] != last_through:
            (out / "report.json").write_text(json.dumps(r, indent=1))
            write_html(r, out / "dashboard.html")
            if not args.quiet:
                print_report(r)
                print(f"\nWrote {out/'dashboard.html'}")
            if args.webhook:
                try:
                    post_discord(args.webhook, r)
                except Exception as e:  # noqa: BLE001
                    print(f"Discord post failed: {e}", file=sys.stderr)
            last_through = r["data_through"]
        if not args.watch:
            break
        # GGG publishes each hour a little after it closes; check every 10 minutes.
        time.sleep(600)


if __name__ == "__main__":
    main()
