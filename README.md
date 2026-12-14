# PoE2 Exchange Flip Tracker

Ranks Path of Exile 2 Currency Exchange trades by profit, using GGG's official hourly exchange data:
`https://web.poecdn.com/api/currency-exchange/poe2/<hour>`. The endpoint is public and needs no OAuth.
Item names come from RePoE (`repoe-fork.github.io/poe2`). You only need Python 3.10+ and its standard library.

## What it finds

| Tab | What it is | How to trade it |
|---|---|---|
| **Loops** | A → B → C → A cycles where the average traded prices in the three markets disagree, e.g. Exalted → Orb of Chance → Divine → Exalted. | Buy the middle item in its cheap market and sell it in its dear one. The **Open %** bars show how many of the last 24 hours the gap was open. |
| **Lowball fishing** | Loops over 100% margin. They come from players accepting bad ratios, often paying a whole Divine for something worth part of one. | Leave small, patient orders at those ratios. |
| **Dips** | Items trading well below their 24-hour median while volume holds up. | Buy and hold, but check why the price dropped first. |
| **My currency** | What you hold. GGG's API can't read PoE2 stashes, so you hover a stack in game, press Ctrl+C and paste it (several items at once is fine), or type `Divine Orb: 14`. | Every loop is then planned in whole items from your stash, starting at whichever currency you hold that pays best. "Only trades I can make now" filters and sorts loops by profit on your stash. |
| **Deal log** | Your actual fills. It values your net position at current prices and adds up profit per strategy. | Saved in the browser, with CSV export and import. |

**Whole items:** each loop also shows the smallest whole-number batch that keeps at least half its margin. For each leg the planner gets `floor(have × rate)` and gives only what that needs, keeping the rest. That's why some loops show **from 93 Exalted Orb** rather than 1.

**Important:** prices are hourly volume-weighted averages, not the live order book, and the data lags about 1–2 hours.
Each leg shows its usual hourly price range. Where inside that range you set your orders decides your real margin,
so confirm in game before you commit a large stack.

## Run

```bash
python3 poe2_flip_tracker.py --contact "your-discord-or-email"
# writes out/dashboard.html and out/report.json, and prints the top deals
```

Useful flags:

```
--league "Conquerors of Wraeclast"   league name exactly as GGG spells it
--min-flow 2        divine-equivalent traded per hour on every leg (raise it to ignore thin markets)
--min-margin 0.03   3% minimum
--min-persistence 0.5   gap must have been open in at least half of the lookback hours
--lookback 24 --window 3    hours of history / hours used for "current" prices
--webhook URL       post the top deals to a Discord channel (or set POE2_FLIP_WEBHOOK)
--watch             keep running and refresh when each new hour is published
```

## Keep it running (Oracle Cloud / any Linux box)

cron, 20 minutes past each hour:

```cron
20 * * * * cd /opt/poe2-flip-tracker && /usr/bin/python3 poe2_flip_tracker.py --quiet --contact you --webhook "$POE2_FLIP_WEBHOOK" >> run.log 2>&1
```

To view the dashboard from your browser, serve the `out/` folder, e.g. `python3 -m http.server 8080 -d out`
behind your usual reverse proxy, or copy `dashboard.html` somewhere you can open it.

## Notes

- Published hours never change, so they are cached in `.cache/hours/` and each run only downloads the new hour.
- The script waits 1 second between requests and sends a User-Agent with your contact. Please leave that in place.
- poe.ninja shows similar data on its economy pages, but its API gives one blended price per item, and its terms
  ask third-party tools to call it from a backend. That's why this tool reads GGG's per-pair data directly.
