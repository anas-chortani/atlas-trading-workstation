"""Grounded technical discussion with optional installed local-model wording."""
import re
import math
import time
from datetime import datetime, timezone
from .core import SPECS


def configuration(workspace=None):
    if workspace is not None and getattr(workspace,"copilot",None) is not None:
        return workspace.copilot.status()
    return {"provider": "local", "configured": False, "free_only": True,
            "model": "Free local workspace tools"}


def _pair_in_message(workspace,message):
    if re.search(r"\bgold\b",message,re.I):return "XAUUSD"
    if re.search(r"\b(?:bitcoin|btc(?:[/ -]?usd)?)\b",message,re.I):return "BTCUSD"
    matches=re.findall(r"\b(?:XAU|EUR|GBP|USD|JPY|AUD|NZD|CAD|CHF)[/ -]?(?:EUR|GBP|USD|JPY|AUD|NZD|CAD|CHF)\b",message.upper())
    if matches:return re.sub(r"[/ -]","",matches[0])
    stocks=getattr(workspace,"stocks",None)
    known=(set(stocks.histories)|set(stocks.universe)) if stocks is not None else set()
    for token in re.findall(r"\$?\b[A-Z]{1,5}(?:[.-][A-Z])?\b",message.upper()):
        if token.lstrip("$") in known:return token.lstrip("$")
    return getattr(workspace,"assistant_symbol",None) or workspace.live.active_symbol


def _digits(symbol):
    return int(SPECS.get(symbol,{}).get("display_digits",3 if symbol.endswith("JPY") else 5 if symbol in SPECS else 2))


def _value(value,digits=2):
    return f"{value:.{digits}f}" if not isinstance(value,bool) and isinstance(value,(int,float)) and math.isfinite(value) else "unavailable"


def _technical_text(workspace,symbol,item=None):
    item=item or {}
    features=item.get("indicators") or workspace.scans.get(symbol,{}).get("indicators") or {}
    scan=workspace.scans.get(symbol,{})
    price=item.get("current_price") or scan.get("price")
    if not features:return "No loaded, completed-candle indicator evidence is available for this chart yet."
    e50,e100=features.get("ema50"),features.get("ema100")
    trend=("upward alignment" if all(isinstance(v,(int,float)) for v in (price,e50,e100)) and price>e50>e100
           else "downward alignment" if all(isinstance(v,(int,float)) for v in (price,e50,e100)) and price<e50<e100 else "mixed or warming up")
    histogram=features.get("macd_hist")
    momentum="unavailable" if histogram is None else "positive" if histogram>0 else "negative" if histogram<0 else "neutral"
    atr=features.get("atr14")
    atr_pct=100*atr/price if isinstance(atr,(int,float)) and isinstance(price,(int,float)) and price>0 else None
    lines=["Evidence on completed candles",
           f"Trend: EMA50 {_value(e50,_digits(symbol))}, EMA100 {_value(e100,_digits(symbol))}; {trend}.",
           f"Momentum: MACD histogram {_value(histogram,6)} ({momentum}); RSI14 {_value(features.get('rsi14'))}.",
           f"Volatility: ATR14 {_value(atr,_digits(symbol))}, about {_value(atr_pct)}% of the reference price. ATR is descriptive, not an exit-time prediction."]
    kind,volume=features.get("volume_kind"),features.get("volume")
    if volume is None:lines.append("Volume: unavailable from this history; no volume confirmation can be inferred.")
    else:
        units="traded shares" if kind=="trade" else "received price updates" if kind=="quote_updates" else "feed tick count" if kind=="tick" else "provider-specific units"
        lines.append(f"Activity: {_value(volume,0)} {units}; relative to prior 20 bars {_value(features.get('relative_volume20'))}×. This does not identify institutional holdings.")
    support,resistance=features.get("support"),features.get("resistance")
    if isinstance(support,(int,float)) and isinstance(resistance,(int,float)):
        lines += ["",f"Bull case: a completed close above {_value(resistance,_digits(symbol))} with trend and momentum agreement; a failed breakout back into the range weakens it.",
                  f"Bear case: a completed close below {_value(support,_digits(symbol))} with downward confirmation; a recovery into the range weakens it.",
                  "These are conditions to investigate, not new entries. The current data gates and setup card still decide Buy / Sell / Wait."]
    return "\n".join(lines)


def _indicator_kinds(message):
    """Recognize named chart studies without treating arbitrary substrings as indicators."""
    patterns = (
        ('ma', r'\b(?:moving averages?|ma|sma\s*\d*|ema\s*\d*)\b'),
        ('bollinger', r'\b(?:bollinger(?:\s+bands?)?|bb)\b'),
        ('fibonacci', r'\b(?:fibonacci|fib)(?:\s+retracement)?\b'),
        ('macd', r'\bmacd\b'), ('momentum', r'\bmomentum\b'),
        ('cci', r'\bcci\b|commodity channel index'),
        ('stochastic', r'\bstoch(?:astic)?(?:\s+oscillator)?\b'),
        ('adx', r'\badx\b|average directional index'),
        ('ichimoku', r'\bichimoku\b|cloud indicator'),
        ('zigzag', r'\bzig\s*-?\s*zag\b'),
        ('rsi', r'\brsi\b|relative strength index'),
        ('pivots', r'\bpivot(?:\s+points?)?\b'),
        ('camarilla', r'\bcamarilla\b'),
        ('supporting', r'\bsupporting indicators?\b|\b(?:atr|donchian|vwap|volume)\b'),
    )
    if re.search(r'\b(?:all|these|requested|chart) indicators?\b|indicator library', message, re.I):
        return [kind for kind,_ in patterns]
    return [kind for kind,pattern in patterns if re.search(pattern,message,re.I)]


def _indicator_text(workspace,symbol,message):
    """Explain exact saved closed-bar readings without fetching, fitting or acting."""
    kinds = _indicator_kinds(message)
    timeframe = getattr(workspace,'dataset_timeframe','M15')
    raw = workspace.chart_features() if callable(getattr(workspace,'chart_features',None)) else {}
    rows = raw.get(symbol,[]) if isinstance(raw,dict) else []
    now = time.time()
    # The chart service already excludes forming bars. Check its explicit close
    # timestamp again rather than use an older scan or a current forming quote.
    closed = [row for row in rows if isinstance(row,dict)
              and isinstance(row.get('closed_at'),(int,float)) and not isinstance(row.get('closed_at'),bool)
              and math.isfinite(row['closed_at']) and 0 < row['closed_at'] <= now]
    latest = closed[-1] if closed else {}
    raw_annotations = workspace.chart_annotations() if callable(getattr(workspace,'chart_annotations',None)) else {}
    annotations = raw_annotations.get(symbol,{}) if isinstance(raw_annotations,dict) else {}
    annotations = annotations if isinstance(annotations,dict) else {}
    source = str(getattr(workspace,'data_source','unidentified source'))
    label = 'PRACTICE' if any(term in source.lower() for term in ('synthetic','practice','sample','demo')) else 'COMPLETED HISTORY'
    digits = _digits(symbol)
    value = lambda key,places=digits: _value(latest.get(key),places)
    lines = [f'{symbol} · {timeframe} chart indicators',
             f'Data: {label} · source: {source}. Completed-candle as of {_utc(latest.get("closed_at"))}.']
    if not latest:
        lines.append('No completed chart-indicator row is loaded for this market; readings remain unavailable. Stock-screener scores do not substitute for missing chart studies.')
    if 'ma' in kinds:
        lines.append('Moving averages smooth completed closes and describe trend. '
                     f'EMA50 {value("ema50")}, EMA100 {value("ema100")}, EMA200 {value("ema200")}; '
                     f'SMA20 {value("sma20")}, SMA50 {value("sma50")}, SMA200 {value("sma200")}.')
    if 'bollinger' in kinds:
        lines.append('Bollinger Bands measure dispersion around the 20-close mean: '
                     f'lower {value("bollinger_lower20")}, middle {value("bollinger_middle20")}, upper {value("bollinger_upper20")}; '
                     f'bandwidth {value("bollinger_bandwidth_pct",2)}%. Bands use two population standard deviations.')
    if 'macd' in kinds:
        lines.append('MACD compares trend momentum: '
                     f'EMA12−EMA26 {value("macd",6)}, EMA9 signal {value("macd_signal",6)}, histogram {value("macd_hist",6)}.')
    if 'momentum' in kinds:
        lines.append('Momentum (10) measures the price-unit change from the close ten observed bars earlier: '
                     f'{value("momentum10")}. It is distinct from percentage ROC10 {value("roc10",2)}%.')
    if 'cci' in kinds:
        lines.append('CCI20 measures typical-price deviation from its mean, scaled by mean absolute deviation: '
                     f'{value("cci20",2)}. Large positive/negative readings describe unusually high/low deviation.')
    if 'stochastic' in kinds:
        lines.append('Stochastic locates the close inside its recent high/low range: '
                     f'14-bar %K {value("stochastic_k14",2)}, three-observation %D {value("stochastic_d3",2)}.')
    if 'adx' in kinds:
        lines.append('ADX14 measures trend strength, not direction by itself: '
                     f'ADX {value("adx14",2)}, +DI {value("plus_di14",2)}, −DI {value("minus_di14",2)}. '
                     'The directional components must be considered separately from strength.')
    if 'ichimoku' in kinds:
        lines.append('Ichimoku uses 9/26/52-bar range midpoints: '
                     f'Tenkan {value("ichimoku_tenkan9")}, Kijun {value("ichimoku_kijun26")}; '
                     f'current cloud A {value("ichimoku_cloud_a")}, B {value("ichimoku_cloud_b")}. '
                     'The current cloud comes from values computed 26 observed bars earlier. Forward spans are indicator geometry, not future prices; Chikou is visual only.')
    if 'zigzag' in kinds:
        zigzag = annotations.get('zigzag') or {}
        pivots = zigzag.get('confirmed_pivots') or []
        last = pivots[-1] if pivots else {}
        provisional = zigzag.get('provisional') or {}
        lines.append('ZigZag is Atlas’s close-based ATR14 × 2 reversal variant. '
                     f'Last confirmed {last.get("type","swing")} {_value(last.get("price"),digits)}, confirmed {_utc(last.get("confirmed_at"))}. '
                     f'Current provisional candidate {_value(provisional.get("price"),digits)} may move; it is not a confirmed signal.')
    if 'fibonacci' in kinds:
        fibonacci = annotations.get('fibonacci') or {}
        if fibonacci.get('status') == 'AVAILABLE' and fibonacci.get('levels'):
            levels = ', '.join(f'{_value(level.get("ratio")*100,1)}%: {_value(level.get("price"),digits)}'
                               for level in fibonacci['levels'] if isinstance(level.get('ratio'),(int,float)))
            lines.append('Fibonacci retracement is geometry between the latest two confirmed opposite close swings. '
                         f'Confirmed {_utc(fibonacci.get("confirmed_at"))}; levels {levels}. '
                         'Ratios mark possible pullback areas, not established support or win odds.')
        else:
            lines.append('Fibonacci retracement: unavailable until two opposite close swings are confirmed. '
                         'The manual Fibonacci drawing tool remains available for anchors you choose.')
    if 'rsi' in kinds:
        lines.append('RSI14 measures the balance of smoothed gains and losses on a 0–100 scale: '
                     f'{value("rsi14",2)}. Extreme readings describe momentum conditions rather than automatic entries.')
    if 'pivots' in kinds or 'camarilla' in kinds:
        context = latest.get('pivot_context') or {}
        status = latest.get('pivot_status','unavailable')
        lines.append('Pivot reference: '+str(context.get('basis') or 'unavailable').replace('_',' ')+
                     f'; period {_utc(context.get("period_start"))} to {_utc(context.get("period_end"))}; status {status}.')
        if context.get('unavailable_reason'):lines.append(str(context['unavailable_reason']))
        if context.get('carried_over_weekend'):lines.append('This complete Friday reference is explicitly carried across the weekend.')
        if 'pivots' in kinds:
            lines.append('Traditional floor pivots describe possible support/resistance from prior H/L/C: '
                         f'P {value("pivot_p")}; R1 {value("pivot_r1")}, R2 {value("pivot_r2")}, R3 {value("pivot_r3")}; '
                         f'S1 {value("pivot_s1")}, S2 {value("pivot_s2")}, S3 {value("pivot_s3")}.')
        if 'camarilla' in kinds:
            lines.append('Camarilla levels use prior close ± 1.1 × range divided by 12/6/4/2: '+
                         '; '.join(f'H{index} {value("camarilla_h"+str(index))}, L{index} {value("camarilla_l"+str(index))}'
                                   for index in range(1,5))+'.')
        if context.get('session_policy'):lines.append(str(context['session_policy']))
    if 'supporting' in kinds:
        volume,kind = latest.get('volume'),latest.get('volume_kind')
        activity = ('unavailable; no volume confirmation is inferred' if volume is None else
                    _value(volume,0)+' '+str(kind or 'unknown provenance')+' units; relative activity '+value('relative_volume20',2)+'×')
        lines.append('Supporting tools add context: '
                     f'ATR14 {value("atr14")} ({value("atr_pct",2)}%); '
                     f'Donchian20 low {value("donchian_low20")}, high {value("donchian_high20")}; volume {activity}. '
                     'Received quote-update/tick counts are feed activity, not global traded Forex volume. '
                     'Session VWAP requires genuine trade volume and remains unavailable when that data is absent.')
    if re.search(r'\b(?:luken|mcdx|l3)\b',message,re.I):
        lines.append('LUKEN V4, MCDX PLUS and L3 remain unavailable until their exact source scripts or published formulas are supplied.')
    lines.append('These are descriptive chart studies, not trade signals, win probabilities or guarantees. '
                 'They do not change ML validation accuracy or override data freshness and Wait conditions.')
    return '\n'.join(lines)


def _stock_text(workspace,message,symbol):
    stocks=getattr(workspace,"stocks",None)
    if stocks is None:return "The stock screener is not available in this workspace."
    if any(term in message.lower() for term in ("refresh","scan ","find stock")):
        try:stocks.scan({})
        except ValueError as exc:return str(exc)+"\nOpen the Stock momentum screen to inspect saved daily research."
    state=stocks.state()
    rows=state.get("rows",[])
    selected=next((row for row in rows if row["symbol"]==symbol),None)
    mentioned={token.lstrip("$") for token in re.findall(r"\$?\b[A-Z]{1,5}(?:[.-][A-Z])?\b",message.upper()) if token.lstrip("$") in stocks.histories}
    comparison=any(word in message.lower() for word in ("compare","leaders","best","better","versus"," vs ","screen","stocks","momentum")) or len(mentioned)>1 or selected is None
    shown=([row for row in rows if row["symbol"] in mentioned] if mentioned else [row for row in rows if row["symbol"]!="SPY"][:5]) if comparison else [selected]
    if not shown:return "No stock history is loaded yet. Open Stock momentum, choose up to five tickers and scan. SPY is included as the benchmark; requests share your free data budget."
    lines=[f"Daily stock momentum · as of {state.get('as_of') or 'unavailable'} · benchmark SPY"]
    if state.get("error"):lines.append("The latest refresh failed; the following research is saved history.")
    for row in shown:
        lines += ["",f"{row['symbol']}: {row['status']} · checklist {_value(row.get('momentum_score'))}/100 · close ${_value(row.get('price'))}",
                  f"5 / 20 / 60-session price changes: {_value(row.get('roc5_pct'))}% / {_value(row.get('roc20_pct'))}% / {_value(row.get('roc60_pct'))}%.",
                  f"Relative strength vs SPY: {_value(row.get('relative_strength20_pct'))} percentage points over matching 20-session dates; share volume {_value(row.get('relative_volume20'))}× its prior mean.",
                  f"Trend/momentum: EMA50 {_value(row.get('ema50'))}, EMA100 {_value(row.get('ema100'))}; MACD histogram {_value(row.get('macd_hist'),4)}.",
                  f"Daily ATR {_value(row.get('atr_pct'))}%; average daily dollar volume ${_value(row.get('avg_dollar_volume20'),0)}."]
        if row.get("reasons"):lines.append("Evidence: "+" ".join(row["reasons"][:2]))
        if row.get("blockers"):lines.append("Needs attention: "+" ".join(row["blockers"][:2]))
    lines += ["","WATCH is a research shortlist, not a live entry instruction. These are split-adjusted daily price returns, not dividend-inclusive total returns. A small chosen watchlist is not the whole stock market."]
    return "\n".join(lines)


def _research_text(workspace,symbol,message):
    lab=getattr(workspace,"research",None)
    if lab is None:return "Local ML research is not available in this workspace."
    report=(workspace.research_state() if hasattr(workspace,"research_state") else lab.state()).get("reports",{}).get(symbol)
    if any(term in message.lower() for term in ("run ml","run research","train model","train the model","test model")):
        try:
            if hasattr(workspace,'research_jobs'):
                job=workspace.research_jobs.submit({'symbol':symbol,'horizon_bars':4})
                return 'Local research queued for '+symbol+'. Job '+job['id']+'. The existing research panel will update when validation finishes; no forecast or trade has been produced yet.'
            workspace.run_research({"symbol":symbol,"horizon_bars":4})
            report=(workspace.research_state() if hasattr(workspace,"research_state") else lab.state()).get("reports",{}).get(symbol)
        except ValueError as exc:return str(exc)
    if not report:return "No ML report is saved for "+symbol+". Open the ML research panel and run the selected market. Atlas compares small regularized models with time-ordered validation and withholds predictions when evidence is insufficient."
    validation=report.get("validation_v2") or report.get("validation",{})
    prediction=report.get("prediction",{})
    regime=report.get("regime",{})
    lines=[f"{symbol} · {report.get('timeframe','')} local ML research",f"Regime: {regime.get('label','unknown')}; ATR {_value(regime.get('atr_percent'))}%.",
           f"Validation: {report.get('validation_status','unknown')}; {validation.get('independent_samples',validation.get('sample_count',0))} independent labelled samples; {(validation.get('holdout') or {}).get('test_count',validation.get('test_count',0))} holdout cases."]
    holdout=validation.get("holdout") or {}
    metrics=holdout.get("metrics") or {}
    baseline=holdout.get("baseline_metrics") or {}
    if metrics:lines.append(f"Unseen holdout Brier score {_value(metrics.get('brier'),4)} vs prior-baseline {_value(baseline.get('brier'),4)}; lower is better.")
    selected=validation.get('selected_model') or {}
    if selected:
        lines.append(f"Development-selected model: {selected.get('id')}; drift check: {(validation.get('drift') or {}).get('status','unknown')}. Development comparisons are selection evidence; only the final holdout is unseen.")
    edge=report.get('edge_test') or {}
    if edge:
        lines.append('Cost-aware edge verdict: '+str(edge.get('verdict','no_edge_detected')).replace('_',' ')+'. Hypothetical research observations, not P&L.')
    provenance=report.get("provenance",{})
    from .timeframes import timeframe_seconds
    last=provenance.get("last_bar_close")
    fresh=isinstance(last,(int,float)) and 0<=time.time()-last<=2*timeframe_seconds(report.get("timeframe","M15"))
    source=str(provenance.get("source","")).lower()
    probability=prediction.get("probability_up")
    if probability is None or not fresh or any(term in source for term in ("sample","synthetic","demo","practice")):
        why=prediction.get("withheld_reason") or ("The saved report is stale; refresh research before using its directional estimate." if not fresh else "The probability is withheld by the evidence gate.")
        lines.append("Directional estimate WITHHELD: "+why)
    else:
        lines.append(f"Research estimate of a higher close: {_value(100*probability)}% over {prediction.get('horizon_bars')} observed bars. This is not a TP-before-SL chance or a trading win probability.")
    for scenario in report.get("scenarios",[])[:2]:
        lines.append(f"{scenario.get('direction','Scenario')}: {scenario.get('condition','')} Confirmation level {_value(scenario.get('confirmation_level'),_digits(symbol))}; opposite boundary {_value(scenario.get('invalidation'),_digits(symbol))}.")
    lines.append("The model cannot override stale data, missing confirmations or Wait. Costs and execution are outside this direction classifier; historical validation does not establish profitability.")
    live_review=report.get("catalyst_review") or {}
    if live_review:
        lines.append("Automatic catalyst review: "+str(live_review.get("status","unknown"))+"; checked "+_utc(live_review.get("checked_at"))+".")
        lines.extend(str(reason) for reason in live_review.get("reasons",[])[:3])
        lines.append("Headlines are current risk context, not historically trained or backtested features of this price-only model.")
    return "\n".join(lines)


def _utc(value):
    if isinstance(value,(int,float)) and math.isfinite(value) and value>0:
        return datetime.fromtimestamp(value,timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    return 'not available'


def _catalyst_text(workspace,symbol):
    monitor=getattr(workspace,"catalysts",None)
    if monitor is None:return 'Automatic catalyst sources are not available in this workspace.'
    context=monitor.context(symbol)
    lines=[f"Latest available official catalysts · {symbol}",
           "Atlas reviews the latest available inputs every 3 seconds. Publishers set their own release and cache timing.",
           f"Coverage status: {context.get('status','unknown')}. Last source check: {_utc(context.get('checked_at'))}."]
    risk=context.get('event_risk') or {}
    if isinstance(risk,dict) and risk.get('requires_review'):
        lines.append('A recent relevant announcement requires review before a new entry or a live ML forecast.')
    items=[item for item in context.get('items',[]) if isinstance(item,dict) and item.get('date_status') not in ('future','missing','invalid')]
    if not items:lines.append('No dated relevant publication is available in the connected sources. This does not mean no market catalyst exists.')
    for item in items[:5]:
        lines.append(f"{item.get('publisher') or item.get('source_name') or item.get('source_id','Official source')} | {_utc(item.get('published_at'))} | {item.get('title','Untitled publication')}")
        if item.get('url'):lines.append(str(item['url']))
    lines.append('Publication time and first-observed time are separate. A headline alone does not establish direction, consensus surprise or profitability. Coverage is incomplete; scheduled calendar events remain separate manual inputs.')
    return '\n'.join(lines)


def _cot_text(context):
    if not context:
        return "COT context is disabled or unavailable for this market."
    lines = [f"{context['instrument']} COT · {context['freshness']} · {context['agreement']}",
             context["explanation"]]
    if context.get("position_date"):
        lines.append(f"Positions dated {context['position_date']} · "
                     f"{context['publication_basis'].lower()} {_utc(context['available_at'])}.")
        if context["percentile"] is not None:
            lines.append(f"Positioning percentile {context['percentile']:.1f} over "
                         f"{context['sample_count']} reports · {context['crowding'].lower()} crowding.")
        lines.append(context["source"])
    return "\n".join(lines)


def _plan_text(item):
    symbol=item['symbol']
    tracked=item.get('tracked_plan')
    if tracked and tracked.get('status')=='WATCHING':
        digits=_digits(symbol)
        monitor=item.get('monitoring_action','REVIEW')
        title='HOLD / monitor your saved plan' if monitor=='HOLD' else 'REVIEW your saved plan before relying on it'
        review=datetime.fromtimestamp(tracked['review_at'],timezone.utc).strftime('%H:%M UTC')
        return (f"{symbol}: {title}\n"
                f"Original entry: {tracked['entry']:.{digits}f}\n"
                f"SL: {tracked['stop_loss']:.{digits}f}\nTP: {tracked['take_profit']:.{digits}f}\n"
                f"Review by {review}. This is a review deadline, not a predicted closing time.\n\n"
                'Atlas is observing an analysis plan, not managing a broker position. Sampled prices can miss intrabar touches. '
                +('A data or setup condition needs attention; do not read stale data as fresh Hold guidance.' if monitor!='HOLD' else 'This is not a new entry signal.'))
    action=item['action']
    lines=[f"{symbol} {item.get('timeframe','M15')}: {action}",item.get('headline','Wait for a clearer setup.')]
    if item.get('blockers'):
        lines += ['What to wait for: '+item['blockers'][0]]
    elif item.get('reasons'):
        lines += [item['reasons'][0]]
    if item.get('entry') and item.get('stop_loss') is not None:
        digits=_digits(symbol)
        entry=item['entry']
        label='Practice example only' if item.get('hypothetical') else 'Indicative analysis plan'
        lines += ['',label,
                  f"Entry zone: {entry['low']:.{digits}f} - {entry['high']:.{digits}f}",
                  f"SL (stop-loss): {item['stop_loss']:.{digits}f}",
                  f"TP (take-profit): {item['take_profit']:.{digits}f}",
                  f"Reward / risk: {item['reward_risk']:.1f} to 1"]
        window=item.get('holding_time')
        if window:
            lines += [f"Planning window: about {window['min_minutes']} to {window['max_minutes']} minutes.",
                      'This is not a countdown: price may hit SL/TP sooner, later, or never.']
    else:
        lines += ['No confirmed entry, SL/TP or time estimate is available yet. Do not invent a trade just to have one.']
    if item.get('hypothetical'):
        lines += ['This chart is practice/history. Connect current market data before considering a live entry.']
    return '\n'.join(lines)


def answer(workspace,message):
    if not isinstance(message,str) or not 1<=len(message.strip())<=6000:
        raise ValueError('Type a question between 1 and 6,000 characters.')
    message=message.strip()
    lower=message.lower()
    selected_symbol=_pair_in_message(workspace,message)
    tool='opportunity_analysis'
    if re.search(r'\b(place|execute|submit|send)\b.{0,30}\b(order|trade)\b',lower):
        return {'reply':'Atlas cannot place trades or connect to a broker. I can draw and explain a setup, show its entry zone, SL and TP, and observe a plan you choose to track.','tool':'execution_boundary','provider':'local'}
    if any(term in lower for term in ('hello','how to use','beginner','get started','help me start')):
        tool='getting_started'
        reply=('Three simple steps:\n1. Open Settings, create a market-data account, and paste its API key.\n'
               '2. Click Find opportunities. Select a pair to see its chart and drawings.\n'
               '3. Read the Buy / Sell / Wait card. An eligible plan includes entry, stop-loss, take-profit and an estimated planning window.\n\n'
               'Wait means the rules do not support an entry yet. A checklist score is not a chance of winning.')
    elif re.search(r"\bcot\b|commitments of traders|institutional positioning", lower):
        tool = "cot_context"
        analysis = workspace.opportunities()
        reply = _cot_text(analysis["opportunities"].get(selected_symbol, {}).get("cot"))
    elif any(term in lower for term in ('catalyst','news','announcement','fomc','cpi','nfp')):
        tool='catalyst_review'
        reply=_catalyst_text(workspace,selected_symbol)
        if re.search(r'\bml\b',lower) or 'model' in lower:reply+='\n\n'+_research_text(workspace,selected_symbol,message)
    elif re.search(r'\bml\b',lower) or any(term in lower for term in ('machine learning','train model','train the model','run research','validation','regime','model research','test model')):
        tool='model_research'
        reply=_research_text(workspace,selected_symbol,message)
    elif _indicator_kinds(lower) and not (
            _indicator_kinds(lower)==['momentum']
            and not re.search(r'\bmomentum\s+indicator\b',lower)
            and (any(term in lower for term in ('stock','equities','screener'))
                 or selected_symbol in getattr(getattr(workspace,'stocks',None),'histories',{}))):
        tool='indicator_explanation'
        reply=_indicator_text(workspace,selected_symbol,message)
    elif any(term in lower for term in ('stock','equities','equity momentum','screener')) or selected_symbol in getattr(getattr(workspace,'stocks',None),'histories',{}):
        tool='stock_momentum'
        reply=_stock_text(workspace,message,selected_symbol)
    elif 'strateg' in lower:
        tool='strategy_explanation'
        reply=(f"Atlas checks three simple ideas on completed {workspace.dataset_timeframe} candles:\n\n"
               '1. Breakout: price closes beyond support or resistance, and the trend agrees.\n'
               '2. Trend pullback: price returns to the trend area, then rejects it in the trend direction.\n'
               '3. Range rejection: in a sideways market, price rejects an edge instead of drifting in the middle.\n\n'
               'Atlas waits when no checklist is complete, price has left the entry zone, or data is too old. '
               'These are experimental rules, not proven profit signals.')
    elif any(term in lower for term in ('success','failure','winning','win rate','results','outcomes')):
        tool='opportunity_results'
        tracking=workspace.observations.snapshot()
        totals=tracking['summary']
        rate='not available yet' if totals['success_rate'] is None else f"{totals['success_rate']:.1f}% of {totals['decisive']} decisive cases"
        reply=(f"Atlas has saved {totals['total']} eligible live opportunities automatically.\n"
               f"TP verified: {totals['success']}; SL verified: {totals['failure']}; "
               f"still open: {totals['unresolved']}; uncertain: {totals['ambiguous']}; expired: {totals['expired']}.\n"
               f"Observed success rate: {rate}.\n\n"
               'Open Plans & results to inspect each original entry, SL, TP and outcome note or export the full history. '
               'These are hypothetical price-level outcomes, not executed trades or verified profits. '
               'A candle touching both levels is uncertain; Atlas does not count it as a success.')
    elif any(term in lower for term in ('luken','mcdx',' l3','macd','ema 50','ema50','ema 100','ema100','volume')):
        tool='indicator_explanation'
        reply=('Atlas calculates EMA50 and EMA100 to show trend, and MACD (12/26 with a 9-period signal) to show momentum. '
               'Settings lets you require their agreement before an opportunity qualifies.\n\n'
               'The Forex/gold history feed does not provide global traded volume. A streamed bar may show the number of price updates received by Atlas; '
               'that is feed activity, not the total volume traded in the Forex market. Requiring unavailable volume means Wait.\n\n'
               'LUKEN V4, MCDX PLUS and L3 need your exact source scripts or public formulas. They are labelled unavailable until their definitions are supplied.')
    elif any(term in lower for term in ('notifi','alert','timeframe','time frame','seconds','free')):
        tool='live_preferences'
        reply=(f"The selected chart uses {workspace.dataset_timeframe}. Choose 1m, 5m, 15m, 30m, 1h, 4h or 1d above the chart. "
               'Drag to move through history; use the wheel to zoom, the price axis to adjust the scale, and Latest / Fit to return.\n\n'
               'In Settings, enable desktop notifications and optionally sound. Keep Atlas and its browser page running to receive alerts. '
               'Each new eligible opportunity is saved even when you do not click Track, and its outcome is checked automatically.\n\n'
               +workspace.live.status()['refresh_note']+'\n\n'
               'Atlas uses free local explanations and never buys a subscription or extra credits.')
    elif any(term in lower for term in ('what is','what does','meaning','mean by')) and any(term in lower for term in ('stop','take profit','sl','tp')):
        tool='glossary'
        reply=('Stop-loss (SL) is the planned exit if price moves against your idea. Take-profit (TP) is the planned profit-taking level. '
               'For a Buy, SL is below entry and TP above it; for a Sell, the order reverses. '
               'The planning window is only a review range, not a promise that price will reach either level on time. '
               'Actual fills can differ from these indicative provider prices.')
    elif any(term in lower for term in ('connect','api key','provider','live data','market data')):
        tool='connection_status'
        status=workspace.live.status()
        reply=(f"Market data: {status['status'].replace('_',' ')}.\n\n"
               'Open Settings -> create a Twelve Data account -> copy its API key -> paste it and click Save & connect. '
               'Atlas is independent of your trading platform. Gold/XAUUSD can be selected in the watchlist; entitlement and timing are determined by its provider. Your key stays on this computer.\n\n'
               +status['refresh_note'])
        if status.get('last_error'):reply+='\n\nLatest connection message: '+status['last_error']
    elif any(term in lower for term in ('journal','audit','recent decisions','activity')):
        tool='journal_snapshot'
        reply='Recent activity\n\n'+'\n'.join(f"{e['timestamp'][:19]} UTC | {e['message']}" for e in workspace.store.events(6))
    elif any(term in lower for term in ('news','calendar')):
        tool='economic_calendar'
        status=workspace.calendar_state()
        reply=(_catalyst_text(workspace,selected_symbol)+'\n\n'
               f"There are {len(status.get('blackouts',[]))} active manually entered calendar blackout windows. "
               'Official published-news feeds do not provide a complete future release calendar or consensus forecasts.')
    elif any(term in lower for term in ('backtest','replay','simulate')):
        tool='portfolio_replay'
        result=workspace.run_replay({})
        m=result['metrics']
        reply=(f"Historical test on {workspace.data_source}: {m['total_trades']} simulated trades, "
               f"net ${m['net_profit']:,.2f}, maximum drawdown {m['max_drawdown_pct']:.2f}%.\n\n"
               'This is the older EMA-crossover research baseline, not a performance test of the new three-strategy opportunity scanner. '
               'It does not establish future results. The simpler main screen focuses on current setups.')
    elif any(term in lower for term in ('earnings','pelosi','congress','filing')):
        tool='capability_status'
        reply='Those equity-research modules are not part of this Forex-focused screen. The available strategies are breakouts, trend pullbacks and range-edge rejections, plus a BTC/USD volatility-squeeze breakout that replaces range rejections for crypto.'
    elif any(term in lower for term in ('risk','budget','margin','capital','lot size')) and not any(term in lower for term in ('stop','sl','tp','this setup')):
        tool='risk_snapshot'
        reply=('SL is the price where the plan is invalidated; TP is the planned target. A 2:1 reward/risk ratio means the target distance is about twice the modelled loss distance. '
               'That ratio is not a win probability. Gaps and execution costs can make a loss larger than planned. '
               'Atlas does not know your real account or place orders, so it does not prescribe a live lot size. '
               f"The retained historical replay uses {workspace.settings['risk_per_trade']*100:.2f}% planned equity risk per trade.")
    else:
        if any(term in lower for term in ('find','scan','search','best','refresh','look for')):
            try:workspace.find_opportunities()
            except ValueError as exc:
                return {'reply':str(exc)+'\nOpen Settings if your data connection needs attention.','tool':'connection_status','provider':'local'}
        analysis=workspace.opportunities()
        explicit=bool(re.search(r'\b(?:XAU|EUR|GBP|USD|JPY|AUD|NZD|CAD|CHF)[/ -]?(?:EUR|GBP|USD|JPY|AUD|NZD|CAD|CHF)\b',message.upper()) or re.search(r'\bgold\b',lower) or re.search(r'\b(?:bitcoin|btc)\b',lower))
        symbol=_pair_in_message(workspace,message)
        if not explicit and any(term in lower for term in ('best','all pairs','opportunities')):
            symbol=analysis.get('best_symbol') or symbol
        item=analysis['opportunities'].get(symbol)
        if item is None:
            reply='That pair is not loaded. Choose up to four supported markets in Settings, then refresh the market data.'
        else:
            reply=_plan_text(item)
            reply+='\n\n'+_technical_text(workspace,symbol,item)
            if item.get("cot"):
                reply += "\n\n" + _cot_text(item["cot"])
            if any(term in lower for term in ('best','all pairs','opportunities')) and not analysis.get('best_symbol'):
                reply='No pair currently qualifies for a fresh Buy or Sell entry. Waiting is the current result.\n\n'+reply
            plan=item.get('tracked_plan')
            if plan and plan.get('status')=='WATCHING':
                reply+='\n\nYou are observing a saved plan for this pair. This is not a broker position, and sampled quotes can miss intrabar touches.'
    provider='local'
    copilot=getattr(workspace,'copilot',None)
    if copilot is not None and copilot.status().get('configured'):
        try:
            reply=copilot.explain(message,reply,workspace.assistant_context())
            provider='ollama'
        except (ValueError,OSError,TimeoutError):
            reply+='\n\nOptional local model commentary is unavailable or unverified; this is the deterministic Atlas tool report.'
            provider='local-fallback'
    return {'reply':reply,'tool':tool,'provider':provider}
