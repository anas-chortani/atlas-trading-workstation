# Dark workstation redesign

## Scope and architecture

Atlas retains its static HTML, dependency-free JavaScript and SVG charts,
served by the existing Python loopback application. This is the existing
application frontend, with the same four navigation destinations and saved
workflows. No framework, external font, image service, broker, paid service,
database migration or API contract was introduced.

The audit found an inconsistent mix of white/green research panels, teal chart
surfaces, large promotional headings, hardcoded colors and undersized controls.
The redesign uses a shared charcoal/violet surface system, restrained ambient
radial gradients, compact headings, fine separators and tabular numerical text.
Emerald, pink and amber retain financial/status meanings; violet identifies
workspace selection, research and unread alerts. Local/system fonts keep the
application usable offline.

## Frontend organization

- `web/index.html`: existing control IDs and workflows retained; dark browser
  color scheme, compact screen headings, labelled navigation destinations,
  skip link and interactive chart region.
- `web/app.css`: shared color, spacing, radius and state tokens; shell,
  navigation, chart tools, market cards, plans, tables, settings, research,
  catalyst and assistant components; responsive grids and reduced motion.
- `web/activity.css`: journal records, distinct user-reported results, reference
  levels and the native trade-editor dialog.
- `web/notifications.css`: inbox, unread states, badges and alert controls.
- `web/indicator-chart.js`: shared literal chart colors, allowing standalone
  SVG exports to retain their appearance without CSS or network access.
- `web/app.js`: chart presentation and navigation accessibility. A conservative
  content signature preserves an existing chart SVG on unchanged snapshots.
  Changed observations, controls, drawings, selected market/timeframe, source,
  freshness or candle-boundary context invalidate that signature. Scheduling,
  SSE framing and data calculations remain in the existing architecture.

Research, Practice/History/Live distinctions, source freshness, incomplete
volume, missing-session indicators and hypothetical-observation caveats remain
visible. The redesign does not turn checklist scores into win probabilities.
Actual trade fills remain blank until entered by the user. Automatic market
observations and user-reported outcomes remain separate.

## Verification

The existing 481-test regression suite passed in 165.939 seconds. The final
suite, including five new frontend tests, passed 486 tests in 160.921
seconds. After the responsive-chart and notification refinements, the final
regression run passed **486 tests in 160.723 seconds**
(`tmp/redesign-complete-tests.log`). These runs used the prepared Python environment with loopback access
for isolated HTTP tests. An earlier sandboxed baseline could not open its local
sockets; the permitted reruns resolved those infrastructure errors. The logged
research-job storage-failure traceback is an intentional failure-path fixture;
both complete runs end `OK`.

The new tests execute the real chart renderer against an offline DOM fixture,
checking stable SVG identity for equal snapshots and invalidation on changed
observations, controls, source/freshness, drawings, views and markets. They also
check keyboard skip-link routing, active navigation, unique HTML IDs, valid
label/ARIA references, all chart controls and the seven timeframe choices.
Node syntax checks passed for the changed JavaScript modules.

Functional browser checks use a separate loopback workspace with explicitly
artificial Practice histories and journal fixtures. They verify unsaved notes
survive three-second updates, saving a personal record, screener filtering and
empty states, stock selection, keyboard chart panning, zoom/latest, skip-link
navigation, a grounded Practice-labelled ADX explanation, provider error and
engine-disconnection warnings, and recovery. No actual user's journal, alert
receipts or preferences are modified by those tests.

The real SQLite workspace was backed up using SQLite's backup API to
`data/workspace.before-dark-ui-20261111-225408.sqlite3`. Integrity and preserved
record hashes cover the 12 existing opportunities, one personal review,
24 notifications, one research run and protected preferences. Schema version
remains 3. The final real-workspace checks passed after stopping the private QA
server: the original app remains running on port 8848, its protected provider
remains configured, and order execution remains disabled.

## Rendered verification

Browser review completed on 2026-11-12, Africa/Tunis. Viewport dimensions and
document widths were read from the rendered DOM; page overflow was absent at
the checked sizes. Tables and compact navigation retain their own intentional
scrolling where needed.

| Viewport | Checks |
| --- | --- |
| 1440 × 1000 desktop | Markets, charts, all indicator groups, stock rankings, journal/editor, inbox, settings/preferences, catalysts, empty and populated research |
| 1280 × 900 laptop | Real workspace startup, navigation, market cards and chart layout |
| 768 × 1024 tablet | Real journal, navigation and record layout |
| 390 × 844 mobile | Chart axes/labels, stock controls, journal, editor, settings and copilot |

Mobile review found compressed SVG text; native-width/native-height geometry
corrected it for both Forex and stock charts. Shared price-label collision
handling retains every line and full hover title while suppressing overlapping
printed names. The absent-volume explanation wraps within the chart. An opaque
price marker separates the current quote from nearby axis values. The renderer
tests cover 320/390/768/960px widths, resize invalidation, pointer/keyboard
coordinate mapping, text collisions and finite geometry.

The private browser check also verified creating a level, deleting it,
undoing the deletion, save-layout/reload persistence, two indicator selections
surviving reload and SVG download. The downloaded SVG parsed successfully,
retained its native aspect ratio and Practice source label, and contained no
invalid coordinates or external images. Earlier inbox rows display “Saved
opportunity” and “Earlier alert” with their original UTC time; unread remains a
separate state. Recent/old/future/invalid-time transitions are tested without
changing delivery cursors, sounds or read receipts.

There were no console warnings or errors after the final clean real-workspace
load. The temporary test tab/server were closed, the viewport override was
reset, and the actual application remains available in its browser tab.

Screenshots under `output/` include:

- [Real workstation](../output/atlas-dark-real-workstation.png)
- [Real overview](../output/atlas-dark-real-overview.png)
- [Mobile real chart](../output/atlas-dark-mobile-real-chart.png)
- [Tablet journal](../output/atlas-dark-tablet-journal.png)
- [Mobile editor](../output/atlas-dark-mobile-editor.png)
- [Earlier saved alerts](../output/atlas-dark-desktop-alerts.png)

## Limits and changed files

Mobile checks use browser viewport emulation; physical touch hardware was not
tested. Native browser title tooltips remain browser-managed. OS notification
delivery and optional installed Ollama commentary were not reconfigured or
retested; their existing behavior is retained. This visual work establishes no
trading-performance result.

Production changes are confined to `src/trading_agent/web/index.html`,
`app.css`, `activity.css`, `notifications.css`, `app.js`, `indicator-chart.js`
and `notifications.js`. Added tests are `tests/chart_presentation.test.js`,
`tests/test_chart_presentation.py` and `tests/test_frontend_semantics.py`;
`tests/notification_client.test.js` gained recency-rendering cases. README and
this guide document the changes. Python business logic, API contracts,
credentials, storage schema, calculations and market-data integrations remain
in the existing backend.
