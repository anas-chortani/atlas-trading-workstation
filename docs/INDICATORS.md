# Atlas indicator library

Open **Find opportunities → Indicators** to choose studies. Existing quick
controls for EMA50/100, MACD, volume, Bollinger Bands and VWAP remain below the
library. **Save layout** remembers the selected indicators in this browser.
Studies describe observed prices; they are not independent evidence of a trade
edge and never turn a checklist into a win probability.

| Requested tool | Atlas implementation | Purpose |
|---|---|---|
| Moving averages | EMA9/20, EMA50/100, EMA200; SMA20/50/200 | Smooth prices and compare trend alignment. |
| Bollinger Bands | SMA20 ± 2 population standard deviations | Describe dispersion and relative price position. |
| Fibonacci retracement | Automatic confirmed swing; original manual two-anchor drawing | Inspect potential pullback levels. |
| MACD | 12/26 EMA difference, 9-period signal and histogram | Compare trend and momentum changes. |
| Momentum | Close minus the close 10 observed bars earlier | Measure price-change speed in price units. |
| CCI | 20-period typical-price deviation / (.015 × mean absolute deviation) | Describe deviations from a recent average. |
| Stochastic | Fast %K14 and three-value %D | Locate the close within its recent high-low range. |
| ADX | Wilder14, with +DI and −DI | ADX measures strength; directional indices add direction. |
| Ichimoku | 9/26/52, cloud displacement 26; optional visual Chikou | Compare midpoint trend and cloud support/resistance context. |
| ZigZag | Atlas completed-close reversal variant, 2× ATR14 | Highlight confirmed swings and filter smaller moves. |
| RSI | Wilder14 | Describe momentum and overbought/oversold context. |
| Pivot Points | Traditional floor P, R1–R3, S1–S3 | Describe prior-session reference levels. |
| Camarilla | H1–H4 and L1–L4 | Describe close-centered prior-session levels. |
| Supporting indicators | ATR/ATR%, ROC10, Donchian20, source volume/activity, trade-volume VWAP | Complement price/volatility analysis without fabricating measurements. |

## Timing and interpretation

All server chart features come from completed candles. Forming/future candles
are excluded. Historical studies count observed bars and never fill missing
prices or volume. New time-series study paths split at unavailable observations
and interval gaps; retrospective swing geometry is labelled separately.

Ichimoku Tenkan and Kijun use the midpoint of their high-low windows. Span A is
their midpoint; span B uses 52 bars. Computed spans have a distinct origin time
and are plotted 26 chart intervals ahead. The full cloud aligned to current
prices needs 78 completed bars. The forward area contains indicator geometry,
not future candles or generated price forecasts. Chikou shifts observed closes
back by 26 observed bars for display only; it is absent from model features and
must not be interpreted as information historically available at the plotted bar.

ZigZag uses completed **closes**, rather than an unknown intrabar high/low path.
The reversal threshold is two ATR14 values frozen when a candidate extreme is
updated. An anchor is emitted on its later confirmation row, not written into a
past feature row. Its `confirmed_at` is the nominal close of that actual
confirmation candle. The latest candidate is provisional and is excluded from
solid chart anchors. This explicitly labelled Atlas variant differs from
fixed-percentage and other ZigZag implementations. A retrospective line does
not mean a swing could have been identified at its earlier anchor time.

Automatic Fibonacci uses the latest two confirmed opposite close swings known
at the visible chart's end. Levels start at the later confirmation time and
include 0%, 23.6%, 38.2%, 50%, 61.8%, 78.6% and 100%. Zero is the latest swing
endpoint; 100% returns to the prior anchor. Fifty percent is a conventional
retracement, not itself a Fibonacci ratio. Panning backward filters out later
confirmations. Manual Fibonacci drawing remains available for user-chosen anchors.

## Session pivots

Intraday pivots require the complete prior UTC day reconstructed from real chart
candles. A genuine already-cached completed D1 candle for the same loaded
provider/symbol can supply a missing session, with that basis labelled. No new
provider request is made to calculate an indicator. Complete chart-derived
history takes priority. Missing weekdays and partial days remain unavailable;
Monday may carry a complete Friday across the weekend. These are UTC levels,
not a claim to match a broker's New York-close session.

Daily charts use the previous observed completed daily candle, explicitly a date
key rather than a full venue calendar. Provider daily OHLC can differ from
intraday aggregation; provenance records the chosen basis. Short 1-minute
histories may lack a complete day and have no cached D1 fallback, in which case
the chart explains why pivots are unavailable.

Floor formulas: P=(H+L+C)/3; R1=2P−L; S1=2P−H; R2/S2=P±(H−L);
R3=H+2(P−L); S3=L−2(H−P). This traditional-floor R3/S3 convention differs from
the separately named Classic variant. Camarilla H1–H4/L1–L4 are
C ± 1.1×(H−L)/(12, 6, 4, 2). Levels can be crossed without reversal.

## JSON fields

`state.indicator_catalog` retains the three existing API families (trend,
momentum, volatility), with additive study entries, purpose/formula/notes and
warm-up metadata. Conditional swing/session warm-ups are null rather than a
promise that a fixed candle count supplies the required context.
`state.supporting_indicator_catalog` describes complementary tools.

`state.chart_features[SYMBOL]` retains up to 500 completed rows keyed by opening
`timestamp`, with exact `closed_at` and `close`. New scalar fields:

- `momentum10`.
- `ichimoku_tenkan9`, `ichimoku_kijun26`, `ichimoku_span_a/b` (origin values),
  `ichimoku_cloud_a/b` (aligned values from 26 observed bars earlier).
- `zigzag_pivot_price/timestamp/type`, `zigzag_confirmed_bar_timestamp` (opening
  timestamp), `zigzag_pivot_atr`, `zigzag_candidate_price/timestamp/type`,
  `zigzag_reversal_threshold`, `zigzag_status`.
- `pivot_p`, `pivot_r1/r2/r3`, `pivot_s1/s2/s3`, `camarilla_p`,
  `camarilla_h1/h2/h3/h4`, `camarilla_l1/l2/l3/l4`, `pivot_status`, `pivot_context`.

`pivot_context` supplies reference session start/end, availability time,
reference H/L/C, basis, UTC policy, weekend-carry flag and unavailable reason.
`state.chart_annotations[SYMBOL]` supplies source/timeframe, up to 200 confirmed
ZigZag pivots with actual close-time `confirmed_at`, a separately provisional
candidate, confirmed Fibonacci anchors/levels and gap notes, current pivot
status/context and Ichimoku displacement notes. The frontend combines these
with visible row events and filters by the visible end's completion time.
All returned nested data are detached from immutable-content caches.

These studies are available for charting and grounded assistant explanations.
They were **not** silently added to the trained ML vectors, fitted models or
strategy entry gates. Existing research validation and data-quality gates remain
in effect. Source-required LUKEN V4, MCDX PLUS and L3 remain unavailable without
their exact formulas; these additions do not impersonate them.

Implementation references: [Fidelity Ichimoku](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/ichimoku-cloud),
[Fidelity Momentum](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/momentum),
[Fidelity Fibonacci](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/fibonacci-retracement),
[TradingView ZigZag limitations](https://www.tradingview.com/support/solutions/43000591664-zigzag-indicator/),
[TradingView pivot formulas/session inputs](https://www.tradingview.com/support/solutions/43000521824-pivot-points-standard/).
These support formula definitions, not profitability claims.
