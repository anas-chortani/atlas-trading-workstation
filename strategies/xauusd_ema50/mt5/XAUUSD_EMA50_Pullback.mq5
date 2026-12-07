//+------------------------------------------------------------------+
//| XAUUSD_EMA50_Pullback.mq5                                        |
//| One strategy: XAUUSD M15 EMA50 pullback.                         |
//|  BUY : prev close > EMA50, candle touches EMA50, closes above it |
//|  SELL: prev close < EMA50, candle touches EMA50, closes below it |
//|  SL 5 USD / TP 10 USD sent WITH the order (broker-side stops).   |
//|  Risk 0.5% of equity or a fixed lot. Max 2 trades per day.       |
//|  One position at a time. Plain MQL5: no DLL, no external files.  |
//|  1.10: signal funnel statistics, daily summary, daily-loss lock  |
//|        and peak-equity drawdown lock (persistent).               |
//+------------------------------------------------------------------+
#property copyright "Project-specific source - full ownership to the client"
#property version   "1.10"
#property strict
#property description "XAUUSD M15 EMA50 pullback with on/off button, risk or fixed lot, broker-side SL/TP and mobile push alerts."

#include <Trade/Trade.mqh>

enum ENUM_LOT_MODE { LOT_RISK_PERCENT = 0, LOT_FIXED = 1 };

input group "Strategy"
input ENUM_TIMEFRAMES InpTimeframe      = PERIOD_M15; // Signal timeframe
input int             InpEmaPeriod      = 50;         // EMA period
input double          InpStopLossUsd    = 5.0;        // Stop loss distance (USD price move)
input double          InpTakeProfitUsd  = 10.0;       // Take profit distance (USD price move)
input int             InpMaxTradesPerDay = 2;         // Max entries per server day

input group "Position size"
input ENUM_LOT_MODE   InpLotMode        = LOT_RISK_PERCENT; // Lot mode
input double          InpRiskPercent    = 0.5;        // Risk % of equity (risk mode)
input double          InpFixedLots      = 0.10;       // Lot size (fixed mode)
input double          InpMaxLots        = 5.0;        // Hard maximum lot size

input group "Execution"
input double          InpMaxSpreadUsd   = 0.80;       // Skip entry if spread is wider (USD)
input int             InpDeviationPoints = 30;        // Max slippage (points)
input long            InpMagic          = 50150;      // Magic number
input bool            InpStartEnabled   = true;       // Trading ON when first attached

input group "Account protection"
input double          InpDailyLossPercent    = 2.0;  // Stop new entries for the day after this equity loss % (0 = off)
input double          InpMaxDrawdownPercent  = 10.0; // Lock new entries at this % below peak equity (0 = off)
input bool            InpResetDrawdownLock   = false; // Set true once to clear the drawdown lock and peak

input group "Alerts"
input bool            InpPushAlerts     = true;       // Push to MT5 mobile app (works with screen off)
input bool            InpPopupAlerts    = true;       // Terminal pop-up alert
input bool            InpSoundAlerts    = true;       // Play a sound in the terminal
input string          InpSoundFile      = "alert2.wav"; // Terminal sound file
input bool            InpDailySummary   = true;       // Push a daily signal/trade summary

CTrade   trade;
int      emaHandle = INVALID_HANDLE;
datetime lastBarTime = 0;
bool     tradingOn = true;
string   btnName = "EMA50PB_TOGGLE";
string   gvName;
string   gvBase;

// Signal funnel: every signal is counted once, under the reason it was or was not traded.
enum FUNNEL { F_SIGNAL = 0, F_TRADED, F_OFF, F_POSITION, F_DAILY_LIMIT, F_SPREAD, F_LOT, F_ALGO, F_RISK_LOCK, F_ORDER_FAILED, F_COUNT };
string   funnelNames[F_COUNT] = { "signals", "traded", "skipped_ea_off", "skipped_position_open", "skipped_daily_limit",
                                  "skipped_spread", "skipped_min_lot_risk", "skipped_algo_disabled", "skipped_risk_lock", "order_failed" };
long     dayCount[F_COUNT];
long     totalCount[F_COUNT];
int      currentDay = -1;

//+------------------------------------------------------------------+
int OnInit()
{
   if(InpStopLossUsd <= 0 || InpTakeProfitUsd <= 0 || InpEmaPeriod < 2 || InpMaxTradesPerDay < 1)
      return INIT_PARAMETERS_INCORRECT;
   if(StringFind(_Symbol, "XAU") < 0)
      Print("Warning: this EA is designed for XAUUSD; attached to ", _Symbol);
   emaHandle = iMA(_Symbol, InpTimeframe, InpEmaPeriod, 0, MODE_EMA, PRICE_CLOSE);
   if(emaHandle == INVALID_HANDLE)
      return INIT_FAILED;
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpDeviationPoints);
   trade.SetTypeFillingBySymbol(_Symbol);
   trade.SetMarginMode();
   gvBase = StringFormat("EMA50PB.%I64d.%s.%I64d", AccountInfoInteger(ACCOUNT_LOGIN), _Symbol, InpMagic);
   gvName = gvBase + ".on";
   if(InpResetDrawdownLock)
   {
      GlobalVariableSet(gvBase + ".ddlock", 0.0);
      GlobalVariableSet(gvBase + ".peak", AccountInfoDouble(ACCOUNT_EQUITY));
      Print("Drawdown lock and peak equity reset by input. Set InpResetDrawdownLock back to false.");
   }
   LoadFunnel();
   tradingOn = GlobalVariableCheck(gvName) ? GlobalVariableGet(gvName) > 0.5 : InpStartEnabled;
   GlobalVariableSet(gvName, tradingOn ? 1.0 : 0.0);
   DrawButton();
   lastBarTime = iTime(_Symbol, InpTimeframe, 0); // never trade on a candle that closed before attaching
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   SaveFunnel();
   if(MQLInfoInteger(MQL_TESTER))
      Print("Signal funnel for the whole test: ", FunnelText(totalCount));
   if(emaHandle != INVALID_HANDLE)
      IndicatorRelease(emaHandle);
   ObjectDelete(0, btnName);
   Comment("");
}

//+------------------------------------------------------------------+
void DrawButton()
{
   if(ObjectFind(0, btnName) < 0)
   {
      ObjectCreate(0, btnName, OBJ_BUTTON, 0, 0, 0);
      ObjectSetInteger(0, btnName, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, btnName, OBJPROP_XDISTANCE, 12);
      ObjectSetInteger(0, btnName, OBJPROP_YDISTANCE, 28);
      ObjectSetInteger(0, btnName, OBJPROP_XSIZE, 170);
      ObjectSetInteger(0, btnName, OBJPROP_YSIZE, 30);
      ObjectSetInteger(0, btnName, OBJPROP_FONTSIZE, 10);
      ObjectSetInteger(0, btnName, OBJPROP_SELECTABLE, false);
   }
   ObjectSetString(0, btnName, OBJPROP_TEXT, tradingOn ? "EMA50 EA: ON" : "EMA50 EA: OFF");
   ObjectSetInteger(0, btnName, OBJPROP_BGCOLOR, tradingOn ? clrSeaGreen : clrFireBrick);
   ObjectSetInteger(0, btnName, OBJPROP_COLOR, clrWhite);
   ObjectSetInteger(0, btnName, OBJPROP_STATE, false);
   Comment(StringFormat("XAUUSD EMA50 pullback | %s | lots: %s | trades today: %d/%d\nToday: %s",
           tradingOn ? "ON" : "OFF (open positions keep their broker SL/TP)",
           InpLotMode == LOT_FIXED ? DoubleToString(InpFixedLots, 2) : DoubleToString(InpRiskPercent, 2) + "% risk",
           TradesToday(), InpMaxTradesPerDay, FunnelText(dayCount)));
   ChartRedraw();
}

void OnChartEvent(const int id, const long &lparam, const double &dparam, const string &sparam)
{
   if(id == CHARTEVENT_OBJECT_CLICK && sparam == btnName)
   {
      tradingOn = !tradingOn;
      GlobalVariableSet(gvName, tradingOn ? 1.0 : 0.0);
      DrawButton();
      Notify(StringFormat("EMA50 EA %s on %s", tradingOn ? "switched ON" : "switched OFF", _Symbol), false);
   }
}

//+------------------------------------------------------------------+
void Notify(const string text, const bool important)
{
   Print(text);
   if(InpPopupAlerts && important) Alert(text);
   if(InpSoundAlerts && important) PlaySound(InpSoundFile);
   if(InpPushAlerts && !MQLInfoInteger(MQL_TESTER) && !SendNotification(text))
      Print("Push notification failed (", GetLastError(), "). Check Tools > Options > Notifications and your MetaQuotes ID.");
}

int TradesToday()
{
   MqlDateTime now;
   TimeToStruct(TimeCurrent(), now);
   now.hour = 0; now.min = 0; now.sec = 0;
   datetime dayStart = StructToTime(now);
   if(!HistorySelect(dayStart, TimeCurrent() + 60))
      return InpMaxTradesPerDay; // fail safe: no new trade when history is unavailable
   int count = 0;
   for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = HistoryDealGetTicket(i);
      if(HistoryDealGetInteger(ticket, DEAL_MAGIC) == InpMagic
         && HistoryDealGetString(ticket, DEAL_SYMBOL) == _Symbol
         && HistoryDealGetInteger(ticket, DEAL_ENTRY) == DEAL_ENTRY_IN)
         count++;
   }
   return count;
}

bool HasOpenPosition()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket > 0 && PositionGetInteger(POSITION_MAGIC) == InpMagic && PositionGetString(POSITION_SYMBOL) == _Symbol)
         return true;
   }
   return false;
}

double NormalizeLots(double lots)
{
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double minLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double maxLot = MathMin(SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX), InpMaxLots);
   if(step <= 0) step = 0.01;
   lots = MathFloor(lots / step + 1e-9) * step;
   lots = MathMax(minLot, MathMin(maxLot, lots));
   return NormalizeDouble(lots, 2);
}

double LotsForRisk(const ENUM_ORDER_TYPE type, const double price)
{
   if(InpLotMode == LOT_FIXED)
      return NormalizeLots(InpFixedLots);
   double stopPrice = type == ORDER_TYPE_BUY ? price - InpStopLossUsd : price + InpStopLossUsd;
   double lossPerLot = 0.0;
   if(!OrderCalcProfit(type, _Symbol, 1.0, price, stopPrice, lossPerLot) || lossPerLot >= 0)
      return 0.0;
   double riskCash = AccountInfoDouble(ACCOUNT_EQUITY) * InpRiskPercent / 100.0;
   double lots = riskCash / MathAbs(lossPerLot);
   double minLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   if(lots < minLot)
   {
      // The broker minimum would risk more than requested: only allow up to 2x the requested risk.
      if(minLot * MathAbs(lossPerLot) > 2.0 * riskCash) return 0.0;
      return minLot;
   }
   return NormalizeLots(lots);
}

//+------------------------------------------------------------------+
//| Signal funnel and account protection                             |
//+------------------------------------------------------------------+
string FunnelText(const long &counts[])
{
   string text = "";
   for(int i = 0; i < F_COUNT; i++)
      if(i == F_SIGNAL || i == F_TRADED || counts[i] > 0)
         text += (text == "" ? "" : ", ") + funnelNames[i] + "=" + IntegerToString(counts[i]);
   return text;
}

int ServerDay(const datetime t) { return (int)(t / 86400); }

void LoadFunnel()
{
   currentDay = (int)(GlobalVariableCheck(gvBase + ".fday") ? GlobalVariableGet(gvBase + ".fday") : ServerDay(TimeCurrent()));
   for(int i = 0; i < F_COUNT; i++)
   {
      string key = gvBase + ".f" + IntegerToString(i);
      dayCount[i] = GlobalVariableCheck(key) ? (long)GlobalVariableGet(key) : 0;
      totalCount[i] = GlobalVariableCheck(key + "t") ? (long)GlobalVariableGet(key + "t") : 0;
   }
}

void SaveFunnel()
{
   GlobalVariableSet(gvBase + ".fday", currentDay);
   for(int i = 0; i < F_COUNT; i++)
   {
      string key = gvBase + ".f" + IntegerToString(i);
      GlobalVariableSet(key, (double)dayCount[i]);
      GlobalVariableSet(key + "t", (double)totalCount[i]);
   }
}

void Count(const FUNNEL reason, const string side, const string detail)
{
   dayCount[reason]++; totalCount[reason]++;
   if(reason != F_SIGNAL)
      Print("Signal ", side, " -> ", funnelNames[reason], detail == "" ? "" : " (" + detail + ")");
   SaveFunnel();
}

// Day roll: send yesterday's summary and reset the daily counters and the day-start equity.
void RollDay()
{
   int today = ServerDay(TimeCurrent());
   if(today == currentDay && GlobalVariableCheck(gvBase + ".daystart"))
      return;
   if(currentDay >= 0 && today != currentDay)
   {
      string summary = StringFormat("EMA50 %s daily summary %s: %s | equity %.2f",
                       _Symbol, TimeToString((datetime)currentDay * 86400, TIME_DATE), FunnelText(dayCount),
                       AccountInfoDouble(ACCOUNT_EQUITY));
      Print(summary);
      if(InpDailySummary && InpPushAlerts && !MQLInfoInteger(MQL_TESTER))
         SendNotification(summary);
      ArrayInitialize(dayCount, 0);
   }
   currentDay = today;
   GlobalVariableSet(gvBase + ".daystart", AccountInfoDouble(ACCOUNT_EQUITY));
   SaveFunnel();
}

// Returns "" when new entries are allowed, otherwise the reason. Locks never touch open positions:
// they keep their broker-side SL/TP.
string RiskLockReason()
{
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   double peak = GlobalVariableCheck(gvBase + ".peak") ? GlobalVariableGet(gvBase + ".peak") : equity;
   if(equity > peak) peak = equity;
   GlobalVariableSet(gvBase + ".peak", peak);
   if(GlobalVariableCheck(gvBase + ".ddlock") && GlobalVariableGet(gvBase + ".ddlock") > 0.5)
      return "drawdown lock active (reset with InpResetDrawdownLock)";
   if(InpMaxDrawdownPercent > 0 && equity <= peak * (1.0 - InpMaxDrawdownPercent / 100.0))
   {
      GlobalVariableSet(gvBase + ".ddlock", 1.0);
      Notify(StringFormat("EMA50 %s DRAWDOWN LOCK: equity %.2f is %.1f%% below peak %.2f. New entries stopped.",
             _Symbol, equity, 100.0 * (1.0 - equity / peak), peak), true);
      return "drawdown lock triggered";
   }
   double dayStart = GlobalVariableCheck(gvBase + ".daystart") ? GlobalVariableGet(gvBase + ".daystart") : equity;
   if(InpDailyLossPercent > 0 && equity <= dayStart * (1.0 - InpDailyLossPercent / 100.0))
      return StringFormat("daily loss limit %.1f%% reached", InpDailyLossPercent);
   return "";
}

//+------------------------------------------------------------------+
void OnTick()
{
   datetime barTime = iTime(_Symbol, InpTimeframe, 0);
   if(barTime == 0 || barTime == lastBarTime)
      return;
   lastBarTime = barTime;
   RollDay();
   DrawButton();

   double ema[];
   ArraySetAsSeries(ema, true);
   if(CopyBuffer(emaHandle, 0, 1, 2, ema) != 2) // ema[0] = closed candle 1, ema[1] = candle 2
      return;
   double close1 = iClose(_Symbol, InpTimeframe, 1), close2 = iClose(_Symbol, InpTimeframe, 2);
   double high1 = iHigh(_Symbol, InpTimeframe, 1), low1 = iLow(_Symbol, InpTimeframe, 1);
   if(close1 == 0 || close2 == 0)
      return;

   bool buySignal  = close2 > ema[1] && low1  <= ema[0] && close1 > ema[0];
   bool sellSignal = close2 < ema[1] && high1 >= ema[0] && close1 < ema[0];
   if(!buySignal && !sellSignal)
      return;
   string side = buySignal ? "BUY" : "SELL";
   Count(F_SIGNAL, side, "");

   if(!tradingOn)                         { Count(F_OFF, side, ""); Notify("EMA50 " + side + " signal on " + _Symbol + " (EA is OFF, no trade)", true); return; }
   if(HasOpenPosition())                  { Count(F_POSITION, side, ""); return; }
   if(TradesToday() >= InpMaxTradesPerDay){ Count(F_DAILY_LIMIT, side, ""); return; }
   string lockReason = RiskLockReason();
   if(lockReason != "")                   { Count(F_RISK_LOCK, side, lockReason); return; }
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED))
                                          { Count(F_ALGO, side, ""); Notify("EMA50 " + side + " signal: enable Algo Trading to trade.", true); return; }

   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick)) return;
   if(tick.ask - tick.bid > InpMaxSpreadUsd) { Count(F_SPREAD, side, DoubleToString(tick.ask - tick.bid, 2) + " USD"); return; }

   int digits = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   double price = buySignal ? tick.ask : tick.bid;
   double sl = NormalizeDouble(buySignal ? price - InpStopLossUsd : price + InpStopLossUsd, digits);
   double tp = NormalizeDouble(buySignal ? price + InpTakeProfitUsd : price - InpTakeProfitUsd, digits);
   double lots = LotsForRisk(buySignal ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, price);
   if(lots <= 0) { Count(F_LOT, side, ""); Notify("EMA50 " + side + " skipped: minimum lot exceeds the risk limit.", true); return; }

   bool sent = buySignal ? trade.Buy(lots, _Symbol, price, sl, tp, "EMA50 pullback BUY")
                         : trade.Sell(lots, _Symbol, price, sl, tp, "EMA50 pullback SELL");
   if(!sent || (trade.ResultRetcode() != TRADE_RETCODE_DONE && trade.ResultRetcode() != TRADE_RETCODE_PLACED))
   {
      Count(F_ORDER_FAILED, side, IntegerToString(trade.ResultRetcode()));
      Notify(StringFormat("EMA50 %s order FAILED: %d %s", side, trade.ResultRetcode(), trade.ResultRetcodeDescription()), true);
      return;
   }
   Count(F_TRADED, side, "");
   EnsureProtection(side);
   Notify(StringFormat("XAUUSD %s %.2f lot @ %s | SL %s | TP %s", side, lots,
          DoubleToString(trade.ResultPrice() > 0 ? trade.ResultPrice() : price, digits),
          DoubleToString(sl, digits), DoubleToString(tp, digits)), true);
}

// Every position must carry a broker-side SL and TP. Re-anchor them to the real fill;
// if the broker refuses the stops, close the position instead of leaving it unprotected.
void EnsureProtection(const string side)
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      int digits = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
      double open = PositionGetDouble(POSITION_PRICE_OPEN);
      bool isBuy = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
      double wantSl = NormalizeDouble(isBuy ? open - InpStopLossUsd : open + InpStopLossUsd, digits);
      double wantTp = NormalizeDouble(isBuy ? open + InpTakeProfitUsd : open - InpTakeProfitUsd, digits);
      double haveSl = PositionGetDouble(POSITION_SL), haveTp = PositionGetDouble(POSITION_TP);
      double tol = SymbolInfoDouble(_Symbol, SYMBOL_POINT) * 2;
      if(haveSl > 0 && haveTp > 0 && MathAbs(haveSl - wantSl) <= tol && MathAbs(haveTp - wantTp) <= tol)
         continue;
      if(!trade.PositionModify(ticket, wantSl, wantTp) && (haveSl == 0 || haveTp == 0))
      {
         trade.PositionClose(ticket);
         Notify("EMA50 " + side + ": broker rejected SL/TP, position closed for safety.", true);
      }
   }
}
//+------------------------------------------------------------------+
