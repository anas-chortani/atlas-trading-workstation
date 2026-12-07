# Atlas v0.8 indicator verification

Verified on 2026-11-11 (Africa/Tunis; the deployment backup uses UTC).

## Regression checks

The final full suite passed: **481 tests in 152.192 seconds**, using
`.venv\Scripts\python.exe -m unittest discover -s tests -q`.
The captured result is `tmp/indicator-final-tests.log`. Its intentional
research-job storage-failure traceback is an injected failure-path test; the
suite finishes `OK`. JavaScript syntax checks also passed for `web/app.js` and
`web/indicator-chart.js`.

New checks cover Momentum and Ichimoku formulas/warm-up, causal confirmed
ZigZag events, Fibonacci confirmation timing, Traditional/Camarilla formulas,
complete-session requirements, weekend carry, genuine cached-D1 provenance,
forming/future candle exclusion, source/timeframe cache invalidation, detached
nested API data, grounded assistant explanations and actual frontend geometry.
Frontend tests cover historical panning without future swing anchors, cloud
displacement, optional visual Chikou, missing-bar gaps and finite SVG paths.
Crowded level names are suppressed without removing their lines or hover titles.

## Running app and saved data

The existing Atlas processes were identified before stopping. SQLite's backup
API created `data/workspace.before-v08-20261110-235042.sqlite3` before loading
v0.8. The restarted app reports `ForexWorkspace/0.8` at the existing loopback
address `http://127.0.0.1:8848`.

Read-only checks confirmed SQLite integrity and preservation of all 12 existing
opportunities, 24 notifications, one personal trade review and one research run,
including frozen plan levels, notification receipts and protected preferences.
The provider remains configured. Schema version remains **3**; this indicator
upgrade adds no migration. Existing journal, inbox and state APIs passed smoke
checks, alongside the new catalog fields, completed-bar fields, annotations and
`/indicator-chart.js` asset. No new dependency was installed.

Browser checks used an isolated, explicitly labelled Practice workspace first,
then the actual restarted app. The six new study controls were checked in the
real app; Ichimoku, Momentum and confirmed swing/Fibonacci geometry rendered.
The actual M5 history lacked a complete previous UTC day, so Traditional and
Camarilla correctly displayed an unavailable explanation. Their rendered levels
were checked with complete-session Practice fixtures and formula tests, rather
than substituting partial real-market data. Save-layout/reload was tested only
in the isolated workspace. The real user's saved layout was not overwritten.
The temporary QA server was stopped; the main app remains running.

Screenshot: `output/atlas-v08-indicators.png` shows the expanded library in the
actual app. It is a point-in-time UI check, not evidence of trading performance.

## Limits

See [INDICATORS.md](INDICATORS.md) for formulas, warm-up, source provenance and
new JSON fields. ZigZag is explicitly a 2×ATR completed-close reversal variant.
Pivots use UTC sessions, not a broker-specific New York session. Missing volume
does not become traded volume or VWAP. New studies are chart/assistant context;
they were not silently added to fitted ML inputs or strategy entry gates.
Trading performance and investment suitability remain unverified.
