//+------------------------------------------------------------------+
//| XAUUSD_EMA50_Pullback.mq5                                        |
//| One strategy: XAUUSD M15 EMA50 pullback.                         |
//|  BUY : prev close > EMA50, candle touches EMA50, closes above it |
//|  SELL: prev close < EMA50, candle touches EMA50, closes below it |
//|  SL 5 USD / TP 10 USD sent WITH the order (broker-side stops).   |
//|  Risk 0.5% of equity or a fixed lot. Max 2 trades per day.       |
//|  One position at a time. Plain MQL5: no DLL, no external files.  |
//+------------------------------------------------------------------+
#property copyright "Project-specific source - full ownership to the client"
#property version   "1.00"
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

input group "Alerts"
input bool            InpPushAlerts     = true;       // Push to MT5 mobile app (works with screen off)
input bool            InpPopupAlerts    = true;       // Terminal pop-up alert
input bool            InpSoundAlerts    = true;       // Play a sound in the terminal
input string          InpSoundFile      = "alert2.wav"; // Terminal sound file

CTrade   trade;
int      emaHandle = INVALID_HANDLE;
datetime lastBarTime = 0;
bool     tradingOn = true;
string   btnName = "EMA50PB_TOGGLE";
string   gvName;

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
   gvName = StringFormat("EMA50PB.%I64d.%s.%I64d.on", AccountInfoInteger(ACCOUNT_LOGIN), _Symbol, InpMagic);
   tradingOn = GlobalVariableCheck(gvName) ? GlobalVariableGet(gvName) > 0.5 : InpStartEnabled;
   GlobalVariableSet(gvName, tradingOn ? 1.0 : 0.0);
   DrawButton();
   lastBarTime = iTime(_Symbol, InpTimeframe, 0); // never trade on a candle that closed before attaching
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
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
   Comment(StringFormat("XAUUSD EMA50 pullback | %s | lots: %s | trades today: %d/%d",
           tradingOn ? "ON" : "OFF (open positions keep their broker SL/TP)",
           InpLotMode == LOT_FIXED ? DoubleToString(InpFixedLots, 2) : DoubleToString(InpRiskPercent, 2) + "% risk",
           TradesToday(), InpMaxTradesPerDay));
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
void OnTick()
{
   datetime barTime = iTime(_Symbol, InpTimeframe, 0);
   if(barTime == 0 || barTime == lastBarTime)
      return;
   lastBarTime = barTime;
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

   if(!tradingOn)                         { Notify("EMA50 " + side + " signal on " + _Symbol + " (EA is OFF, no trade)", true); return; }
   if(HasOpenPosition())                  { Print(side, " signal skipped: a position is already open."); return; }
   if(TradesToday() >= InpMaxTradesPerDay){ Print(side, " signal skipped: daily limit reached."); return; }
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED))
                                          { Notify("EMA50 " + side + " signal: enable Algo Trading to trade.", true); return; }

   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick)) return;
   if(tick.ask - tick.bid > InpMaxSpreadUsd) { Print(side, " skipped: spread ", DoubleToString(tick.ask - tick.bid, 2), " USD too wide."); return; }

   int digits = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   double price = buySignal ? tick.ask : tick.bid;
   double sl = NormalizeDouble(buySignal ? price - InpStopLossUsd : price + InpStopLossUsd, digits);
   double tp = NormalizeDouble(buySignal ? price + InpTakeProfitUsd : price - InpTakeProfitUsd, digits);
   double lots = LotsForRisk(buySignal ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, price);
   if(lots <= 0) { Notify("EMA50 " + side + " skipped: minimum lot exceeds the risk limit.", true); return; }

   bool sent = buySignal ? trade.Buy(lots, _Symbol, price, sl, tp, "EMA50 pullback BUY")
                         : trade.Sell(lots, _Symbol, price, sl, tp, "EMA50 pullback SELL");
   if(!sent || (trade.ResultRetcode() != TRADE_RETCODE_DONE && trade.ResultRetcode() != TRADE_RETCODE_PLACED))
   {
      Notify(StringFormat("EMA50 %s order FAILED: %d %s", side, trade.ResultRetcode(), trade.ResultRetcodeDescription()), true);
      return;
   }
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
