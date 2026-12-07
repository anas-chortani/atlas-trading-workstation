# Atlas v0.7 verification — 2026-11-10

Completed the notification and personal-journal upgrade with no third-party
runtime dependency, broker connection, paid API or new market-data request path.

## Automated checks

Final full suite: **429 tests passed in 158.215 seconds**.
Final syntax checks passed for app.js, activity.js and notifications.js.

Coverage includes journal partial edits, defaults, Taken/Skipped/result counts,
restart persistence, immutable original Atlas outcomes, validation, CSV escaping,
real loopback API contracts and additive v2→v3 migration. Frontend tests verify
that unsaved inputs survive refresh, actual fills start blank, linked alerts open
the right record, failed saves preserve notes and skipped records retain details.

Notification tests cover a 531-event backlog and 6,000-event recovery over the
pump's yield boundary; every cursor is processed while the default inbox renders
only 50 rows. Explicit older pagination, read ceilings, reload/multiple-tab
coordination, stream restoration, denied permissions, network recovery and
desktop-constructor failures retain the saved inbox. The suite deliberately
injects a research-job storage failure; its expected error log is accompanied
by passing recovery assertions, not an application failure.

## Browser workflow

Used an isolated workspace on port 8851 containing explicitly labelled UI TEST
fixtures and no provider connection. Verified entering actual-price test values,
saving Win and notes while Atlas's original Stop first stayed unchanged,
marking another opportunity Skipped, opening the correct saved trade from an
alert, persistent read acknowledgement, and persistence after reload. Typed
notes survived repeated three-second refreshes. No test trades or fabricated
outcomes were inserted into the user's actual workspace.

Browser/OS notification permission was not changed. Real OS popup presentation
remains subject to the user's Enable action, browser support and OS settings.
The browser permission/delivery paths were tested with controlled mocks.

## Installed workspace

Verified the actual v0.6 server's workspace identity and parent/child processes,
then backed up the saved database to:

`data/workspace.before-v07-20261110-141143.sqlite3`

Started the v0.7 server hidden on 127.0.0.1:8848. Read-only verification confirmed
schema 3, SQLite integrity, all 5 old opportunities with unchanged frozen fields,
all 10 notification payloads, the existing ML run, workspace settings and the
configured provider. The new journal and notification endpoints returned valid
data. All personal decisions remain Not decided; no personal results were
invented. The actual browser displayed the 5 saved opportunities and 10 unread
notifications. Preview: `output/atlas-v07-journal.png`.

The isolated QA helper was stopped after verification. Desktop delivery needs
Atlas and the browser page to remain open; missed alerts remain in the durable
inbox. This upgrade makes no claim of trading profitability or guaranteed OS
notification delivery.
