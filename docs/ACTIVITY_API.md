# Atlas v0.7 — notifications and personal trade journal

Local-only APIs inherit the existing Host/Origin checks. No broker, order,
subscription, paid delivery service, account key or new market-data request is
introduced by reading or editing these records.

## Notifications

- `GET /api/notifications?after=0&limit=100` returns `{ok,notifications}`.
  `notifications.items` is ascending by durable integer ID, with original event
  fields, `opportunity_id`, `id`, `read`, `read_at`. It also contains
  `next_after_id`, `has_more`, `cursor_reset`, `stream_id`, and
  `summary:{total,unread,last_id}`. Page limits are 1–200.
- `GET /api/notifications/inbox?limit=50&before=ID` returns a newest-first page,
  `next_before_id`, `has_more`, the same summary and stream identity. Omit `before`
  for the latest page. `state.notifications` contains the latest 50 inbox rows.
- `POST /api/notifications/read` accepts either `{"ids":[1,2]}` or
  `{"through_id":123}`. Acknowledgements are idempotent and shared by the local
  workspace. The through-ID ceiling does not mark later arrivals read. Unknown
  explicit IDs reject the entire request. Response adds updated summary/state.
- Browser delivery acknowledgement is independent of read status. A durable
  localStorage cursor is keyed by workspace `stream_id`. A database restored
  behind the cursor explicitly resets delivery. Pagination drains every event;
  default visible inbox stays at 50 until older pages are requested.
- New captures publish SSE `opportunity`; automatic outcomes publish
  `opportunity_update`; read changes publish `notification_read`. The durable
  cursor/poll path recovers gaps or disconnected SSE sessions.
- Desktop permissions are requested only by the user's Enable action. Desktop
  events retain recorded time and ask the user to review current conditions.
  Events older than five minutes remain in the inbox rather than becoming fresh
  entry guidance. A test notification is explicitly a test and creates no signal.

The program and browser page must remain running for browser desktop delivery.
Browser/OS settings and suspended pages can delay or block presentation. This is
not an independent push/SMS service. No discovery runs while Atlas is stopped.

## Personal journal

- `GET /api/trade-journal?limit=50&offset=0` → `{ok,journal}`. `journal` contains
  every saved opportunity, paginated newest first, with `personal_trade`, full
  history `summary`, total/limit/offset/has_more and an explanatory note.
- `GET /api/trade-journal/opportunity?opportunity_id=ID` → `{ok,opportunity}`
  for one original saved opportunity with its personal review.
- `POST /api/trade-journal/review` → `{ok,review,state}`. Required
  `opportunity_id` must already exist. Optional partial fields:
  `decision` = `UNDECIDED|TAKEN|SKIPPED`;
  `outcome` = `OPEN|WIN|LOSS|BREAKEVEN`;
  `entry_price`, `exit_price`, `stop_loss`, `take_profit`, `size`, `size_unit`,
  `fees`, signed optional `pnl`, `account_currency`, `opened_at`, `closed_at`,
  `reason`, `notes`. Unsupported fields and non-finite values reject atomically.
- Prices/size are positive or null, fees nonnegative or null, P&L signed or null.
  No automatic P&L/R/conversion is inferred. Time fields accept positive Unix
  seconds or timezone-aware ISO values, normalize to UTC seconds, and reject
  close-before-open. Notes max 6,000 characters; reason 1,200; currency 12 ASCII
  letters or empty; size unit 64. Null/empty text clears; null numeric/time clears.
- A new untouched opportunity has a virtual UNDECIDED/OPEN review and blank
  actual-fill fields. `reported_by:'user'` and `effective_outcome` identify the
  active personal result. WIN/LOSS/BREAKEVEN can only be explicitly set while
  TAKEN. Switching to SKIPPED/UNDECIDED without sending outcome retains saved
  details but returns `effective_outcome:null` and excludes it from result counts.
- `summary` covers all records: total, undecided, taken, skipped, reviewed,
  unrecorded, open, win, loss, breakeven, closed. These are user-entered decisions,
  not automatically verified trading performance. `state.trade_journal` is the
  first 50 rows; existing `state.tracking.opportunities` also adds `personal_trade`.
- `GET /api/trade-journal/export` exports all opportunities, frozen Atlas levels/
  observations and separate personal fields. Spreadsheet formula-like strings
  are escaped. Existing `/api/opportunities/export` retains its original columns.
- Saves publish SSE `trade_review`. Open editor inputs are not reset by polls.

## Persistence and migration

Schema v2→v3 creates `opportunity_trade_reviews(opportunity_id,created_at,
updated_at,payload)` plus its updated index, and
`opportunity_notification_reads(notification_id,read_at)`. Original opportunity,
notification, workspace, research and journal tables are retained. Existing
personal records default virtually to Not decided; there is no invented history.
The stable notification stream identity is added to workspace settings. Version
numbers higher than the current schema are preserved. No delete/reset endpoint
was added. User notes/results stay local and are not added to model training.
