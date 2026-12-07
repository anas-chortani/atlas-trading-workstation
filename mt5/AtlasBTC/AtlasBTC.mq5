#property copyright "Atlas - experimental BTCUSD demo EA"
#property version   "1.10"
#property strict
#property description "BTCUSD trend + volatility-squeeze EA. Research tool: no established edge or profit guarantee."
#include <Trade/Trade.mqh>

//+------------------------------------------------------------------+
//| Strategy (evaluated once per completed signal candle):            |
//|  Regime  : trend-timeframe EMA50 vs EMA200 with EMA50 slope.      |
//|  Setup A : Bollinger squeeze (bandwidth in lowest X% of N bars)   |
//|            then a close beyond the prior Donchian boundary.       |
//|  Setup B : trend pullback that touched EMA20 and resumes.         |
//|  Setup C : liquidity sweep of a confirmed swing (swing failure)   |
//|            followed by a market-structure shift, in the trend.    |
//|  Filters : ADX rising + DI agreement, RSI not extreme, ATR% band, |
//|            volatility-shock pause, spread vs price and ATR,       |
//|            rollover window, optional hours/weekend filters.       |
//|  Exits   : broker SL/TP, TP1 partial close + break-even at +1R,   |
//|            ATR chandelier trail on the runner,                    |
//|            after +1.5R, max holding time, equity/loss locks.      |
//+------------------------------------------------------------------+

input group "Account and risk"
input ulong  InpMagic = 21122026;
input bool   InpAllowRealAccount = false;
input double InpRiskPercent = 0.50;            // planned risk per trade, % of equity
input double InpMinLotRiskCapPercent = 1.00;   // allow broker min lot if its risk stays under this %
input double InpDailyLossPercent = 2.0;
input double InpPeakDrawdownPercent = 8.0;
input int    InpMaxTradesPerDay = 4;
input int    InpMaxConsecutiveLosses = 3;
input int    InpCooldownMinutes = 30;
input double InpMaxLots = 0.10;
input double InpMaxMarginFraction = 0.30;
input double InpMinMarginLevel = 250.0;        // skip entries that would push margin level below this %
input bool   InpRequireFlatAccount = false;    // true = block entries if ANY account position/order exists

input group "Execution costs (account currency per lot, price units for BTC)"
input double InpRoundTurnCommissionPerLot = 0.0;
input double InpSlippageReservePrice = 10.0;   // USD per BTC, per side
input double InpMaxSpreadPercent = 0.06;       // spread as % of price (0.06% = $54 at $90k)
input double InpMaxSpreadATR = 0.25;
input double InpMaxCostToStop = 0.25;
input int    InpDeviationPoints = 1500;        // 1500 points = $15 on a 2-digit BTCUSD quote

input group "Timeframes"
input ENUM_TIMEFRAMES InpSignalTF = PERIOD_M15;
input ENUM_TIMEFRAMES InpTrendTF = PERIOD_H1;

input group "Setup A - volatility squeeze breakout"
input bool   InpUseSqueeze = true;
input int    InpBandsPeriod = 20;
input double InpBandsDeviation = 2.0;
input int    InpSqueezeLookback = 120;
input int    InpSqueezeRecentBars = 6;
input double InpSqueezePercentile = 0.20;
input int    InpDonchianBars = 20;

input group "Setup B - trend pullback"
input bool   InpUsePullback = true;
input int    InpPullbackEMA = 20;

input group "Setup C - liquidity sweep + market-structure shift"
input bool   InpUseSweep = true;
input int    InpSweepPivotBars = 3;            // bars each side that confirm a swing
input int    InpSweepSearchBars = 40;          // how far back the swept swing may be
input int    InpSweepWindowBars = 3;           // the sweep must be within the last N closed bars

input group "Shared filters"
input int    InpTrendFastEMA = 50;
input int    InpTrendSlowEMA = 200;
input int    InpATRPeriod = 14;
input int    InpADXPeriod = 14;
input double InpMinADX = 18.0;
input int    InpRSIPeriod = 14;
input double InpMinATRPercent = 0.08;          // ATR as % of price
input double InpMaxATRPercent = 1.50;
input double InpShockATRMultiple = 2.5;        // pause if ATR > multiple x median ATR(100)
input double InpMaxSignalRangeATR = 3.5;
input double InpMaxEntryDriftATR = 0.30;

input group "Exits"
input double InpStopATR = 1.5;
input double InpMaxStopATR = 3.0;
input double InpRewardRisk = 2.5;
input double InpTP1R = 1.0;                    // TP1 at +1R: partial close (0 = off)
input double InpTP1ClosePercent = 50.0;        // % of volume closed at TP1 (needs volume >= 2x min lot)
input double InpBreakEvenR = 1.0;              // 0 = off
input double InpTrailStartR = 1.5;             // 0 = off
input double InpTrailATR = 2.5;
input int    InpMaxHoldingHours = 24;

input group "Schedule - ALL times are broker server time"
input bool   InpTradeWeekends = true;
input int    InpSessionStartHour = 0;
input int    InpSessionEndHour = 24;
input int    InpRolloverAvoidMinutes = 20;     // skip entries +/- N minutes around server midnight
// Optional scheduled release times (US CPI, FOMC, NFP...), "2026.12.10 15:30;2026.12.17 21:00".
input string InpNewsTimes = "";
input int    InpNewsMinutesBefore = 30;
input int    InpNewsMinutesAfter = 30;

CTrade g_trade;
int g_trend_fast=INVALID_HANDLE, g_trend_slow=INVALID_HANDLE, g_sig_fast=INVALID_HANDLE, g_sig_slow=INVALID_HANDLE;
int g_pullback=INVALID_HANDLE, g_atr=INVALID_HANDLE, g_adx=INVALID_HANDLE, g_rsi=INVALID_HANDLE, g_bands=INVALID_HANDLE;
int g_instance_file=INVALID_HANDLE;
string g_key="", g_status="Starting", g_last_setup="-";
bool g_tester=false, g_ready=false, g_day_locked=false, g_peak_locked=false;
bool g_uncertain=false, g_history_dirty=true, g_history_ok=false;
datetime g_day=0, g_last_attempt=0, g_last_bar=0, g_last_exit=0;
datetime g_last_history=0, g_last_close_try=0, g_last_modify_try=0;
double g_day_equity=0.0, g_peak_equity=0.0, g_expected_risk=0.0, g_initial_distance=0.0;
double g_tp1_position=0.0;   // position identifier whose TP1 was already handled
int g_entries=0, g_losses=0;
datetime g_news[];

struct TradeRecord
  {
   ulong id;
   double net;
   datetime opened;
   datetime closed;
   bool has_entry;
   bool is_open;
  };

//--- generic helpers ------------------------------------------------
datetime DayStart(const datetime now)
  {
   MqlDateTime t;
   TimeToStruct(now,t);
   t.hour=0; t.min=0; t.sec=0;
   return StructToTime(t);
  }

uint ServerHash()
  {
   string s=AccountInfoString(ACCOUNT_SERVER);
   uint hash=2166136261;
   for(int i=0;i<StringLen(s);i++)
      hash=(hash^(uint)StringGetCharacter(s,i))*16777619;
   return hash;
  }

bool StateExists(const string suffix) { return GlobalVariableCheck(g_key+suffix); }
double ReadState(const string suffix) { return GlobalVariableGet(g_key+suffix); }
void WriteState(const string suffix,const double value,bool &ok)
  {
   if(GlobalVariableSet(g_key+suffix,value)==0) ok=false;
  }

bool SaveState()
  {
   bool ok=true;
   WriteState(".day",(double)g_day,ok);
   WriteState(".de",g_day_equity,ok);
   WriteState(".peak",g_peak_equity,ok);
   WriteState(".dl",g_day_locked ? 1.0 : 0.0,ok);
   WriteState(".pl",g_peak_locked ? 1.0 : 0.0,ok);
   WriteState(".try",(double)g_last_attempt,ok);
   WriteState(".uncertain",g_uncertain ? 1.0 : 0.0,ok);
   WriteState(".risk",g_expected_risk,ok);
   WriteState(".dist",g_initial_distance,ok);
   WriteState(".tp1",g_tp1_position,ok);
   if(ok) WriteState(".valid",1.0,ok);
   GlobalVariablesFlush();
   if(!ok)
     {
      g_peak_locked=true;
      g_status="State persistence failed: entries locked";
      Print(g_status);
     }
   return ok;
  }

bool LoadState()
  {
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   if(equity<=0.0) return false;
   if(!StateExists(".valid"))
     {
      if(StateExists(".peak") || StateExists(".day") || StateExists(".try"))
        { Print("Incomplete saved state. Review terminal globals; refusing to reset guards."); return false; }
      g_day=DayStart(TimeCurrent());
      g_day_equity=equity;
      g_peak_equity=equity;
      return SaveState();
     }
   string keys[]={".day",".de",".peak",".dl",".pl",".try",".uncertain",".risk"};
   for(int i=0;i<ArraySize(keys);i++)
      if(!StateExists(keys[i]))
        { Print("Missing saved state: ",keys[i]); return false; }
   g_day=(datetime)ReadState(".day");
   g_day_equity=ReadState(".de");
   g_peak_equity=ReadState(".peak");
   g_day_locked=ReadState(".dl")>0.5;
   g_peak_locked=ReadState(".pl")>0.5;
   g_last_attempt=(datetime)ReadState(".try");
   g_uncertain=ReadState(".uncertain")>0.5;
   g_expected_risk=ReadState(".risk");
   g_initial_distance=(StateExists(".dist") ? ReadState(".dist") : 0.0);
   g_tp1_position=(StateExists(".tp1") ? ReadState(".tp1") : 0.0);
   return g_day_equity>0.0 && g_peak_equity>0.0 && g_day>0 &&
          g_day<=DayStart(TimeCurrent());
  }

bool IsOurSelectedPosition()
  {
   return PositionGetString(POSITION_SYMBOL)==_Symbol &&
          (ulong)PositionGetInteger(POSITION_MAGIC)==InpMagic;
  }

bool PositionIdIsOpen(const ulong id)
  {
   for(int i=PositionsTotal()-1;i>=0;i--)
     {
      if(PositionGetTicket(i)==0) continue;
      if((ulong)PositionGetInteger(POSITION_IDENTIFIER)==id) return true;
     }
   return false;
  }

bool HasOwnedPosition()
  {
   for(int i=PositionsTotal()-1;i>=0;i--)
      if(PositionGetTicket(i)>0 && IsOurSelectedPosition()) return true;
   return false;
  }

bool SymbolExposureExists()
  {
   for(int i=PositionsTotal()-1;i>=0;i--)
      if(PositionGetTicket(i)>0 && PositionGetString(POSITION_SYMBOL)==_Symbol) return true;
   for(int i=OrdersTotal()-1;i>=0;i--)
     {
      ulong ticket=OrderGetTicket(i);
      if(ticket>0 && OrderGetString(ORDER_SYMBOL)==_Symbol) return true;
     }
   return false;
  }

// Group deals by position id: partial fills/exits are one trade. Net includes costs.
bool RefreshHistory(const datetime now)
  {
   if(!g_history_dirty && now-g_last_history<30) return g_history_ok;
   g_last_history=now;
   g_history_ok=false;
   if(!HistorySelect(0,now)) return false;
   TradeRecord records[];
   int count=HistoryDealsTotal();
   for(int i=0;i<count;i++)
     {
      ulong deal=HistoryDealGetTicket(i);
      if(deal==0 || HistoryDealGetString(deal,DEAL_SYMBOL)!=_Symbol) continue;
      ENUM_DEAL_TYPE type=(ENUM_DEAL_TYPE)HistoryDealGetInteger(deal,DEAL_TYPE);
      if(type!=DEAL_TYPE_BUY && type!=DEAL_TYPE_SELL) continue;
      ulong id=(ulong)HistoryDealGetInteger(deal,DEAL_POSITION_ID);
      ENUM_DEAL_ENTRY entry=(ENUM_DEAL_ENTRY)HistoryDealGetInteger(deal,DEAL_ENTRY);
      bool own=(ulong)HistoryDealGetInteger(deal,DEAL_MAGIC)==InpMagic;
      int index=-1;
      for(int j=0;j<ArraySize(records);j++)
         if(records[j].id==id) { index=j; break; }
      if(index<0)
        {
         if(!own || entry!=DEAL_ENTRY_IN) continue;
         index=ArraySize(records);
         if(ArrayResize(records,index+1)!=index+1) return false;
         records[index].id=id;
         records[index].net=0.0;
         records[index].opened=0;
         records[index].closed=0;
         records[index].has_entry=false;
         records[index].is_open=false;
        }
      if(entry==DEAL_ENTRY_INOUT || (entry==DEAL_ENTRY_IN && !own))
        { g_peak_locked=true; SaveState(); Print("Mixed/reversed netting position: locked."); return false; }
      datetime time=(datetime)HistoryDealGetInteger(deal,DEAL_TIME);
      records[index].net+=HistoryDealGetDouble(deal,DEAL_PROFIT)+
                          HistoryDealGetDouble(deal,DEAL_COMMISSION)+
                          HistoryDealGetDouble(deal,DEAL_SWAP)+
                          HistoryDealGetDouble(deal,DEAL_FEE);
      if(entry==DEAL_ENTRY_IN)
        {
         records[index].has_entry=true;
         if(records[index].opened==0 || time<records[index].opened)
            records[index].opened=time;
        }
      else if(time>records[index].closed) records[index].closed=time;
     }
   g_entries=0; g_losses=0; g_last_exit=0;
   for(int i=0;i<ArraySize(records);i++)
     {
      records[i].is_open=PositionIdIsOpen(records[i].id);
      if(records[i].has_entry && records[i].opened>=g_day) g_entries++;
      if(!records[i].is_open && records[i].closed>g_last_exit)
         g_last_exit=records[i].closed;
     }
   for(int i=0;i<ArraySize(records)-1;i++)
      for(int j=i+1;j<ArraySize(records);j++)
         if(records[j].closed>records[i].closed)
           { TradeRecord tmp=records[i]; records[i]=records[j]; records[j]=tmp; }
   for(int i=0;i<ArraySize(records);i++)
     {
      if(records[i].is_open || records[i].closed<g_day) continue;
      if(records[i].net>=-0.005) break;
      g_losses++;
     }
   g_history_dirty=false; g_history_ok=true;
   return true;
  }

void UpdateGuards(const datetime now)
  {
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   if(equity<=0.0) { g_peak_locked=true; SaveState(); return; }
   bool changed=false;
   if(!g_day_locked && equity<=g_day_equity*(1.0-InpDailyLossPercent/100.0))
     { g_day_locked=true; changed=true; }
   if(equity>g_peak_equity) { g_peak_equity=equity; changed=true; }
   if(!g_peak_locked && equity<=g_peak_equity*(1.0-InpPeakDrawdownPercent/100.0))
     { g_peak_locked=true; changed=true; }
   if(DayStart(now)>g_day)
     {
      bool carry_liquidation=g_day_locked && HasOwnedPosition();
      g_day=DayStart(now); g_day_equity=equity;
      g_day_locked=carry_liquidation; g_history_dirty=true; changed=true;
     }
   if(RefreshHistory(now) && g_losses>=InpMaxConsecutiveLosses && !g_day_locked)
     { g_day_locked=true; changed=true; }
   if(changed) SaveState();
  }

//--- schedule -------------------------------------------------------
bool SessionOpen(const datetime now)
  {
   MqlDateTime t;
   TimeToStruct(now,t);
   if(!InpTradeWeekends && (t.day_of_week==0 || t.day_of_week==6)) return false;
   return t.hour>=InpSessionStartHour && t.hour<InpSessionEndHour;
  }

bool RolloverWindow(const datetime now)
  {
   if(InpRolloverAvoidMinutes<=0) return false;
   long since=(long)(now-DayStart(now));
   return since<InpRolloverAvoidMinutes*60 || since>86400-InpRolloverAvoidMinutes*60;
  }

bool NewsBlocked(const datetime now)
  {
   for(int i=0;i<ArraySize(g_news);i++)
      if(now>=g_news[i]-InpNewsMinutesBefore*60 && now<=g_news[i]+InpNewsMinutesAfter*60)
         return true;
   return false;
  }

//--- price helpers ----------------------------------------------------
double RoundPrice(const double price,const bool upwards)
  {
   double tick=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   if(tick<=0.0) return 0.0;
   double units=price/tick;
   return NormalizeDouble((upwards ? MathCeil(units-1e-8) : MathFloor(units+1e-8))*tick,_Digits);
  }

bool GetBuffer(const int handle,const int buffer,const int shift,double &value)
  {
   double data[1];
   if(CopyBuffer(handle,buffer,shift,1,data)!=1) return false;
   value=data[0];
   return MathIsValidNumber(value) && value!=EMPTY_VALUE;
  }

// Median ATR over `count` completed bars before shift 1.
bool MedianATR(const int count,double &median)
  {
   double values[];
   if(CopyBuffer(g_atr,0,2,count,values)!=count) return false;
   ArraySort(values);
   median=values[count/2];
   return median>0.0;
  }

// Squeeze: min bandwidth of the last `recent` closed bars <= percentile of the earlier `lookback` bars.
bool SqueezeDetected()
  {
   int total=InpSqueezeLookback+InpSqueezeRecentBars;
   double up[],lo[],mid[];
   ArraySetAsSeries(up,true); ArraySetAsSeries(lo,true); ArraySetAsSeries(mid,true);
   // shift 2.. excludes the breakout bar itself (shift 1).
   if(CopyBuffer(g_bands,1,2,total,up)!=total || CopyBuffer(g_bands,2,2,total,lo)!=total ||
      CopyBuffer(g_bands,0,2,total,mid)!=total) return false;
   double recent_min=DBL_MAX;
   double history[];
   if(ArrayResize(history,InpSqueezeLookback)!=InpSqueezeLookback) return false;
   for(int i=0;i<total;i++)
     {
      if(mid[i]<=0.0) return false;
      double bw=(up[i]-lo[i])/mid[i];
      if(i<InpSqueezeRecentBars) recent_min=MathMin(recent_min,bw);
      else history[i-InpSqueezeRecentBars]=bw;
     }
   ArraySort(history);
   int at=(int)MathFloor((InpSqueezeLookback-1)*InpSqueezePercentile);
   return recent_min<=history[at];
  }

void Display()
  {
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   double daily=(g_day_equity>0.0 ? 100.0*(g_day_equity-equity)/g_day_equity : 0.0);
   double dd=(g_peak_equity>0.0 ? 100.0*(g_peak_equity-equity)/g_peak_equity : 0.0);
   Comment("AtlasBTC 1.10 | ",_Symbol," ",EnumToString(InpSignalTF)," / trend ",EnumToString(InpTrendTF)," | experimental\n",
           "Status: ",g_status,"\n",
           "Last setup: ",g_last_setup,"\n",
           "Equity: ",DoubleToString(equity,2)," ",AccountInfoString(ACCOUNT_CURRENCY),
           " | Risk budget: ",DoubleToString(equity*InpRiskPercent/100.0,2),"\n",
           "Day equity loss: ",DoubleToString(daily,2),"% | Peak DD: ",DoubleToString(dd,2),"%\n",
           "Entries today: ",g_entries,"/",InpMaxTradesPerDay," | Consecutive losses today: ",g_losses,"\n",
           "News blackout entries: ",ArraySize(g_news)," (manual schedule)\n",
           "Server time: ",TimeToString(TimeCurrent(),TIME_DATE|TIME_SECONDS),"\n",
           "State prefix: ",g_key);
  }

//--- position management ----------------------------------------------
bool CloseOwned(const ulong ticket,const string reason)
  {
   Print("Closing ",ticket,": ",reason);
   bool sent=g_trade.PositionClose(ticket,(ulong)InpDeviationPoints);
   uint code=g_trade.ResultRetcode();
   if(!sent || (code!=TRADE_RETCODE_DONE && code!=TRADE_RETCODE_DONE_PARTIAL))
     { Print("Close not confirmed: ",code," ",g_trade.ResultRetcodeDescription()); return false; }
   g_history_dirty=true;
   return true;
  }

// Break-even and ATR chandelier trailing. Only ever tightens the stop.
void TrailStop(const ulong ticket,const datetime now)
  {
   if(g_initial_distance<=0.0 || now-g_last_modify_try<5) return;
   ENUM_POSITION_TYPE type=(ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE);
   bool buy=(type==POSITION_TYPE_BUY);
   double entry=PositionGetDouble(POSITION_PRICE_OPEN);
   double sl=PositionGetDouble(POSITION_SL), tp=PositionGetDouble(POSITION_TP);
   MqlTick tick;
   if(!SymbolInfoTick(_Symbol,tick)) return;
   double price=(buy ? tick.bid : tick.ask);
   double progress=(buy ? price-entry : entry-price)/g_initial_distance;
   double target=sl;
   double buffer=(tick.ask-tick.bid)+InpSlippageReservePrice;
   // TP1: bank part of the position once, then the break-even below protects the runner.
   double position_id=(double)PositionGetInteger(POSITION_IDENTIFIER);
   if(InpTP1R>0.0 && InpTP1ClosePercent>0.0 && progress>=InpTP1R && g_tp1_position!=position_id)
     {
      double volume=PositionGetDouble(POSITION_VOLUME);
      double step=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP), min_lot=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN);
      double part=(step>0.0 ? NormalizeDouble(MathFloor(volume*InpTP1ClosePercent/100.0/step+1e-9)*step,8) : 0.0);
      g_tp1_position=position_id;
      SaveState();
      if(part>=min_lot-1e-9 && volume-part>=min_lot-1e-9)
        {
         bool hedging=(AccountInfoInteger(ACCOUNT_MARGIN_MODE)==ACCOUNT_MARGIN_MODE_RETAIL_HEDGING);
         bool done=(hedging ? g_trade.PositionClosePartial(ticket,part,(ulong)InpDeviationPoints)
                            : g_trade.PositionClosePartial(_Symbol,part,(ulong)InpDeviationPoints));
         g_history_dirty=true;
         PrintFormat("TP1 at %.2fR: partial close %.4f lots %s (retcode %u)",progress,part,
                     done ? "sent" : "FAILED",g_trade.ResultRetcode());
         if(!PositionSelectByTicket(ticket)) return;   // fully closed or re-select failed
         sl=PositionGetDouble(POSITION_SL); tp=PositionGetDouble(POSITION_TP); target=sl;
        }
      else
         Print("TP1 reached: volume too small to split; moving the stop to break-even instead.");
      target=(buy ? MathMax(target,entry+buffer) : MathMin(target,entry-buffer));
     }
   if(InpBreakEvenR>0.0 && progress>=InpBreakEvenR)
      target=(buy ? MathMax(target,entry+buffer) : MathMin(target,entry-buffer));
   if(InpTrailStartR>0.0 && progress>=InpTrailStartR)
     {
      double atr=0.0;
      datetime opened=(datetime)PositionGetInteger(POSITION_TIME);
      int bars=Bars(_Symbol,InpSignalTF,opened,now);
      if(GetBuffer(g_atr,0,1,atr) && bars>0)
        {
         int start=iBarShift(_Symbol,InpSignalTF,opened);
         if(start>=0)
           {
            double extreme=(buy ? iHigh(_Symbol,InpSignalTF,iHighest(_Symbol,InpSignalTF,MODE_HIGH,start+1,0))
                                : iLow(_Symbol,InpSignalTF,iLowest(_Symbol,InpSignalTF,MODE_LOW,start+1,0)));
            if(extreme>0.0)
               target=(buy ? MathMax(target,extreme-InpTrailATR*atr) : MathMin(target,extreme+InpTrailATR*atr));
           }
        }
     }
   target=RoundPrice(target,!buy);
   double tick_size=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   double min_gap=(double)SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL)*_Point+2.0*tick_size;
   bool improves=(buy ? target>sl+tick_size : target<sl-tick_size);
   bool valid=(buy ? tick.bid-target>=min_gap : target-tick.ask>=min_gap);
   if(!improves || !valid) return;
   g_last_modify_try=now;
   if(g_trade.PositionModify(ticket,target,tp))
      PrintFormat("Stop tightened to %.*f (progress %.2fR)",_Digits,target,progress);
   else
      Print("Stop modify failed: ",g_trade.ResultRetcode()," ",g_trade.ResultRetcodeDescription());
  }

void ManagePositions(const datetime now)
  {
   for(int i=PositionsTotal()-1;i>=0;i--)
     {
      ulong ticket=PositionGetTicket(i);
      if(ticket==0 || !IsOurSelectedPosition()) continue;
      string reason="";
      double sl=PositionGetDouble(POSITION_SL), tp=PositionGetDouble(POSITION_TP);
      double entry=PositionGetDouble(POSITION_PRICE_OPEN);
      double volume=PositionGetDouble(POSITION_VOLUME);
      ENUM_POSITION_TYPE type=(ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE);
      bool buy=(type==POSITION_TYPE_BUY);
      bool stop_at_risk=(buy ? sl<entry : sl>entry);
      if(g_peak_locked || g_day_locked) reason="Equity/loss lock";
      else if(sl<=0.0 || tp<=0.0) reason="Missing broker SL/TP";
      else if(stop_at_risk && g_expected_risk>0.0)
        {
         double pnl=0.0;
         ENUM_ORDER_TYPE order=(buy ? ORDER_TYPE_BUY : ORDER_TYPE_SELL);
         if(!OrderCalcProfit(order,_Symbol,volume,entry,sl,pnl)) reason="Cannot verify fill risk";
         else if(MathAbs(pnl)+volume*InpRoundTurnCommissionPerLot>g_expected_risk*1.10)
            reason="Actual fill exceeds risk budget";
        }
      if(reason=="" && now-(datetime)PositionGetInteger(POSITION_TIME)>=InpMaxHoldingHours*3600)
         reason="Maximum holding time";
      if(reason!="")
        {
         g_status=reason;
         if(now-g_last_close_try>=5)
           { g_last_close_try=now; CloseOwned(ticket,reason); }
         continue;
        }
      TrailStop(ticket,now);
     }
  }

bool EntryAllowed(const datetime now)
  {
   if(g_peak_locked) { g_status="Peak drawdown/state lock: review required"; return false; }
   if(g_day_locked) { g_status="Daily loss/streak lock until next server day"; return false; }
   if(g_uncertain) { g_status="Uncertain order result: inspect orders/history; entries locked"; return false; }
   if(!g_history_ok) { g_status="Waiting for reliable trade history"; return false; }
   if(!TerminalInfoInteger(TERMINAL_CONNECTED) || !TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) ||
      !MQLInfoInteger(MQL_TRADE_ALLOWED) || !AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) ||
      !AccountInfoInteger(ACCOUNT_TRADE_EXPERT))
     { g_status="Connection or Algo Trading permission unavailable"; return false; }
   if(InpRequireFlatAccount && (PositionsTotal()>0 || OrdersTotal()>0))
     { g_status="An account position/order already exists"; return false; }
   if(SymbolExposureExists()) { g_status="A position/order on this symbol already exists"; return false; }
   if(!SessionOpen(now)) { g_status="Outside allowed hours/days"; return false; }
   if(RolloverWindow(now)) { g_status="Daily rollover window: spreads often widen"; return false; }
   if(NewsBlocked(now)) { g_status="Scheduled news blackout"; return false; }
   if(g_entries>=InpMaxTradesPerDay) { g_status="Daily trade cap reached"; return false; }
   if(g_last_exit>0 && now-g_last_exit<InpCooldownMinutes*60)
     { g_status="Cooling down after previous trade"; return false; }
   if((ENUM_SYMBOL_TRADE_MODE)SymbolInfoInteger(_Symbol,SYMBOL_TRADE_MODE)!=SYMBOL_TRADE_MODE_FULL)
     { g_status="Symbol does not allow full trading"; return false; }
   long allowed=SymbolInfoInteger(_Symbol,SYMBOL_ORDER_MODE);
   if((allowed&SYMBOL_ORDER_MARKET)==0 || (allowed&SYMBOL_ORDER_SL)==0 || (allowed&SYMBOL_ORDER_TP)==0)
     { g_status="Broker does not support required market order/SL/TP"; return false; }
   return true;
  }

//--- setup C: liquidity sweep + market-structure shift --------------------
// Series indexing: r[0] is the signal candle (shift 1), larger index = older.
// A swing is confirmed by InpSweepPivotBars bars that closed BEFORE the sweep candle.
int SweepSignal(const bool up_regime,const bool down_regime,const double rsi,const double ema20,
                const double atr,double &swing)
  {
   int need=InpSweepWindowBars+InpSweepSearchBars+InpSweepPivotBars+2;
   MqlRates r[];
   ArraySetAsSeries(r,true);
   if(CopyRates(_Symbol,InpSignalTF,1,need,r)!=need) return 0;
   double close=r[0].close, range=r[0].high-r[0].low;
   for(int pass=0;pass<2;pass++)
     {
      bool bull=(pass==0);
      if(bull && !(up_regime && rsi<=65.0 && close>r[0].open && close>=r[0].low+0.65*range && close>ema20)) continue;
      if(!bull && !(down_regime && rsi>=35.0 && close<r[0].open && close<=r[0].high-0.65*range && close<ema20)) continue;
      for(int sw=0;sw<InpSweepWindowBars;sw++)
        {
         double level=0.0; int pivot=-1;
         for(int p=sw+InpSweepPivotBars+1;p<sw+InpSweepSearchBars && p+InpSweepPivotBars<need;p++)
           {
            bool is_pivot=true;
            for(int k=1;k<=InpSweepPivotBars && is_pivot;k++)
               is_pivot=(bull ? r[p].low<r[p-k].low && r[p].low<r[p+k].low
                              : r[p].high>r[p-k].high && r[p].high>r[p+k].high);
            if(is_pivot) { pivot=p; level=(bull ? r[p].low : r[p].high); break; }
           }
         if(pivot<0) continue;
         bool intact=true;
         for(int j=sw+1;j<pivot && intact;j++) intact=(bull ? r[j].close>=level : r[j].close<=level);
         double ema50_at=0.0;
         if(!intact || !GetBuffer(g_sig_fast,0,sw+1,ema50_at)) continue;
         bool swept=(bull ? r[sw].low<level-0.05*atr && r[sw].close>level && r[sw].low<=ema50_at
                          : r[sw].high>level+0.05*atr && r[sw].close<level && r[sw].high>=ema50_at);
         if(!swept) continue;
         double hi=r[1].high, lo=r[1].low;
         for(int j=2;j<=sw+3;j++) { hi=MathMax(hi,r[j].high); lo=MathMin(lo,r[j].low); }
         if(bull && close>hi)
           { g_last_setup="Liquidity sweep BUY"; swing=r[sw].low; return 1; }
         if(!bull && close<lo)
           { g_last_setup="Liquidity sweep SELL"; swing=r[sw].high+(SymbolInfoDouble(_Symbol,SYMBOL_ASK)-SymbolInfoDouble(_Symbol,SYMBOL_BID)); return -1; }
        }
     }
   return 0;
  }

//--- signal ---------------------------------------------------------------
// Returns BUY=1, SELL=-1, none=0. Uses only completed candles (shift >= 1).
int Signal(double &atr,double &swing,const MqlTick &tick)
  {
   g_status="No qualifying closed-candle setup";
   int need=MathMax(InpSqueezeLookback+InpSqueezeRecentBars+5,InpTrendSlowEMA+20);
   if(BarsCalculated(g_trend_slow)<InpTrendSlowEMA+20 || BarsCalculated(g_bands)<need ||
      BarsCalculated(g_sig_slow)<InpTrendSlowEMA+20)
     { g_status="Waiting for indicator warm-up"; return 0; }
   MqlRates bars[];
   ArraySetAsSeries(bars,true);
   int rates=InpDonchianBars+2;
   if(CopyRates(_Symbol,InpSignalTF,1,rates,bars)!=rates) return 0;
   double tf_fast,tf_fast_prev,tf_slow,sig_fast,sig_fast_prev,sig_slow,ema1,ema2,adx,adx_prev,plus,minus,rsi;
   if(!GetBuffer(g_trend_fast,0,1,tf_fast) || !GetBuffer(g_trend_fast,0,4,tf_fast_prev) ||
      !GetBuffer(g_trend_slow,0,1,tf_slow) || !GetBuffer(g_sig_fast,0,1,sig_fast) ||
      !GetBuffer(g_sig_fast,0,6,sig_fast_prev) || !GetBuffer(g_sig_slow,0,1,sig_slow) ||
      !GetBuffer(g_pullback,0,1,ema1) || !GetBuffer(g_pullback,0,2,ema2) ||
      !GetBuffer(g_atr,0,1,atr) || !GetBuffer(g_adx,0,1,adx) || !GetBuffer(g_adx,0,4,adx_prev) ||
      !GetBuffer(g_adx,1,1,plus) || !GetBuffer(g_adx,2,1,minus) || !GetBuffer(g_rsi,0,1,rsi))
     { g_status="Indicator data unavailable"; return 0; }
   double close=bars[0].close, spread=tick.ask-tick.bid;
   if(close<=0.0) return 0;
   double atr_pct=100.0*atr/close;
   if(atr_pct<InpMinATRPercent || atr_pct>InpMaxATRPercent)
     { g_status="Volatility outside allowed ATR% band"; return 0; }
   double median=0.0;
   if(MedianATR(100,median) && atr>InpShockATRMultiple*median)
     { g_status="Volatility shock: ATR far above its median, pausing"; return 0; }
   if(spread>InpMaxSpreadPercent/100.0*tick.bid || spread>InpMaxSpreadATR*atr)
     { g_status="Spread too expensive versus price/volatility"; return 0; }
   if(MathAbs(tick.bid-close)>InpMaxEntryDriftATR*atr)
     { g_status="Entry moved too far from signal close"; return 0; }
   double range=bars[0].high-bars[0].low, body=MathAbs(bars[0].close-bars[0].open);
   if(range<=0.0 || range>InpMaxSignalRangeATR*atr) { g_status="Signal candle too large: no chasing"; return 0; }
   bool up_regime=tf_fast>tf_slow && tf_fast>tf_fast_prev && sig_fast>sig_slow && close>sig_slow;
   bool down_regime=tf_fast<tf_slow && tf_fast<tf_fast_prev && sig_fast<sig_slow && close<sig_slow;
   if(!up_regime && !down_regime) { g_status="No aligned trend regime"; return 0; }
   bool strength=adx>=InpMinADX;
   // Setup A: squeeze breakout of the prior Donchian channel (bars 1..N, excluding signal bar 0).
   if(InpUseSqueeze && strength && adx>adx_prev && body>=0.5*range && SqueezeDetected())
     {
      double hi=bars[1].high, lo=bars[1].low;
      for(int i=2;i<=InpDonchianBars;i++) { hi=MathMax(hi,bars[i].high); lo=MathMin(lo,bars[i].low); }
      if(up_regime && plus>minus && close>hi+0.05*atr && close>=bars[0].low+0.7*range &&
         sig_fast>sig_fast_prev && rsi>=52.0 && rsi<=80.0)
        { g_last_setup="Squeeze breakout BUY"; swing=MathMin(bars[0].low,bars[1].low); return 1; }
      if(down_regime && minus>plus && close<lo-0.05*atr && close<=bars[0].high-0.7*range &&
         sig_fast<sig_fast_prev && rsi>=20.0 && rsi<=48.0)
        { g_last_setup="Squeeze breakout SELL"; swing=MathMax(bars[0].high,bars[1].high)+spread; return -1; }
     }
   // Setup C: sweep of a confirmed swing (swing failure) then a market-structure shift.
   if(InpUseSweep && body>=0.5*range && range<=3.0*atr)
     {
      int dir=SweepSignal(up_regime,down_regime,rsi,ema1,atr,swing);
      if(dir!=0) return dir;
     }
   // Setup B: prior candle touched EMA20, latest candle resumes the trend.
   if(InpUsePullback && strength && body>=0.35*range)
     {
      if(up_regime && plus>minus && bars[1].low<=ema2+0.10*atr && bars[1].close>=ema2-0.50*atr &&
         close>ema1 && close>bars[0].open && close>bars[1].high && close>=bars[0].low+0.65*range &&
         rsi>=45.0 && rsi<=72.0)
        { g_last_setup="Trend pullback BUY"; swing=MathMin(bars[0].low,bars[1].low); return 1; }
      if(down_regime && minus>plus && bars[1].high>=ema2-0.10*atr && bars[1].close<=ema2+0.50*atr &&
         close<ema1 && close<bars[0].open && close<bars[1].low && close<=bars[0].high-0.65*range &&
         rsi>=28.0 && rsi<=55.0)
        { g_last_setup="Trend pullback SELL"; swing=MathMax(bars[0].high,bars[1].high)+spread; return -1; }
     }
   return 0;
  }

//--- order construction ------------------------------------------------------
bool MakeOrder(const int direction,const double atr,const double swing,const MqlTick &tick,
               MqlTradeRequest &request,double &distance_out)
  {
   bool buy=direction>0;
   double entry=(buy ? tick.ask : tick.bid);
   double tick_size=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   double min_gap=(double)SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL)*_Point+2.0*tick_size;
   double distance=MathMax(InpStopATR*atr,(buy ? entry-swing : swing-entry)+0.20*atr);
   distance=MathMax(distance,min_gap+(tick.ask-tick.bid));
   double sl=RoundPrice(entry+(buy ? -distance : distance),!buy);
   distance=MathAbs(entry-sl);
   if(sl<=0.0 || distance>InpMaxStopATR*atr)
     { g_status="Required stop too wide"; return false; }
   double tp=RoundPrice(entry+(buy ? 1.0 : -1.0)*InpRewardRisk*distance,buy);
   if((buy && (tick.bid-sl<min_gap || tp-tick.bid<min_gap)) ||
      (!buy && (sl-tick.ask<min_gap || tick.ask-tp<min_gap)))
     { g_status="Broker minimum stop distance"; return false; }
   double min_lot=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN);
   double step=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP);
   double max_lot=MathMin(InpMaxLots,SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MAX));
   if(min_lot<=0.0 || step<=0.0 || max_lot<min_lot) return false;
   ENUM_ORDER_TYPE type=(buy ? ORDER_TYPE_BUY : ORDER_TYPE_SELL);
   double loss_ref=0.0,slip_ref=0.0,spread_ref=0.0;
   if(!OrderCalcProfit(type,_Symbol,min_lot,entry,sl,loss_ref) || loss_ref>=0.0) return false;
   if(!OrderCalcProfit(type,_Symbol,min_lot,entry,entry+(buy ? -1.0 : 1.0)*2.0*InpSlippageReservePrice,slip_ref) ||
      !OrderCalcProfit(type,_Symbol,min_lot,entry,(buy ? tick.bid : tick.ask),spread_ref)) return false;
   double commission=min_lot*InpRoundTurnCommissionPerLot;
   double risk_per_lot=(MathAbs(loss_ref)+MathAbs(slip_ref)+commission)/min_lot;
   double cost=MathAbs(spread_ref)+MathAbs(slip_ref)+commission;
   if(cost/MathAbs(loss_ref)>InpMaxCostToStop)
     { g_status="Estimated trading costs too large versus stop"; return false; }
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   double risk_budget=equity*InpRiskPercent/100.0;
   double remaining_daily=equity-g_day_equity*(1.0-InpDailyLossPercent/100.0);
   double remaining_peak=equity-g_peak_equity*(1.0-InpPeakDrawdownPercent/100.0);
   double guard_room=MathMin(remaining_daily,remaining_peak)*0.90;
   risk_budget=MathMin(risk_budget,guard_room);
   if(risk_budget<=0.0) return false;
   double lots=NormalizeDouble(MathFloor(MathMin(max_lot,risk_budget/risk_per_lot)/step+1e-9)*step,8);
   if(lots<min_lot-1e-9)
     {
      // Small accounts: BTC min lot is often 0.01 BTC. Allow it only under a hard cap.
      double min_risk=min_lot*risk_per_lot;
      if(min_risk<=equity*InpMinLotRiskCapPercent/100.0 && min_risk<=guard_room)
        { lots=min_lot; risk_budget=min_risk; }
      else
        { g_status="Minimum lot exceeds risk cap: skipping"; return false; }
     }
   if(lots*risk_per_lot>risk_budget+0.000001)
     { g_status="Risk budget exceeded: skipping"; return false; }
   double margin=0.0;
   if(!OrderCalcMargin(type,_Symbol,lots,entry,margin) ||
      margin>AccountInfoDouble(ACCOUNT_MARGIN_FREE)*InpMaxMarginFraction)
     { g_status="Margin reserve would be exceeded"; return false; }
   double used=AccountInfoDouble(ACCOUNT_MARGIN)+margin;
   if(InpMinMarginLevel>0.0 && used>0.0 && 100.0*equity/used<InpMinMarginLevel)
     { g_status="Margin level would fall below "+DoubleToString(InpMinMarginLevel,0)+"%"; return false; }
   ZeroMemory(request);
   request.action=TRADE_ACTION_DEAL;
   request.symbol=_Symbol;
   request.magic=InpMagic;
   request.type=type;
   request.volume=lots;
   request.price=entry;
   request.sl=sl;
   request.tp=tp;
   request.deviation=(ulong)InpDeviationPoints;
   long filling=SymbolInfoInteger(_Symbol,SYMBOL_FILLING_MODE);
   ENUM_SYMBOL_TRADE_EXECUTION execution=(ENUM_SYMBOL_TRADE_EXECUTION)SymbolInfoInteger(_Symbol,SYMBOL_TRADE_EXEMODE);
   if(execution==SYMBOL_TRADE_EXECUTION_INSTANT || execution==SYMBOL_TRADE_EXECUTION_REQUEST)
      request.type_filling=ORDER_FILLING_FOK;
   else if((filling&SYMBOL_FILLING_FOK)!=0) request.type_filling=ORDER_FILLING_FOK;
   else if((filling&SYMBOL_FILLING_IOC)!=0) request.type_filling=ORDER_FILLING_IOC;
   else { g_status="Broker lacks supported FOK/IOC filling"; return false; }
   request.comment="AtlasBTC-v1.1";
   MqlTradeCheckResult check={};
   if(!OrderCheck(request,check) || (check.retcode!=0 && check.retcode!=TRADE_RETCODE_DONE))
     { g_status="OrderCheck refused: "+check.comment; Print(g_status," (",check.retcode,")"); return false; }
   g_expected_risk=risk_budget;
   distance_out=distance;
   return true;
  }

bool DefinitelyNotExecuted(const uint code)
  {
   switch(code)
     {
      case TRADE_RETCODE_REQUOTE:
      case TRADE_RETCODE_REJECT:
      case TRADE_RETCODE_CANCEL:
      case TRADE_RETCODE_INVALID:
      case TRADE_RETCODE_INVALID_VOLUME:
      case TRADE_RETCODE_INVALID_PRICE:
      case TRADE_RETCODE_INVALID_STOPS:
      case TRADE_RETCODE_TRADE_DISABLED:
      case TRADE_RETCODE_MARKET_CLOSED:
      case TRADE_RETCODE_NO_MONEY:
      case TRADE_RETCODE_PRICE_CHANGED:
      case TRADE_RETCODE_PRICE_OFF:
      case TRADE_RETCODE_INVALID_EXPIRATION:
      case TRADE_RETCODE_TOO_MANY_REQUESTS:
      case TRADE_RETCODE_SERVER_DISABLES_AT:
      case TRADE_RETCODE_CLIENT_DISABLES_AT:
      case TRADE_RETCODE_INVALID_FILL:
      case TRADE_RETCODE_INVALID_ORDER:
         return true;
     }
   return false;
  }

void TryEntry(const datetime now,const datetime bar)
  {
   if(!EntryAllowed(now) || bar<=g_last_attempt) return;
   if(now-bar>30) { g_status="Signal entry window passed"; return; }
   MqlTick tick;
   if(!SymbolInfoTick(_Symbol,tick) || tick.ask<=tick.bid || tick.bid<=0.0 ||
      tick.time>now+2 || now-tick.time>5)
     { g_status="Invalid/stale executable quote"; return; }
   double atr=0.0,swing=0.0,distance=0.0;
   int direction=Signal(atr,swing,tick);
   if(direction==0) return;
   MqlTradeRequest request={};
   if(!MakeOrder(direction,atr,swing,tick,request,distance)) return;
   g_last_attempt=bar; g_uncertain=true; g_initial_distance=distance;
   if(!SaveState()) return;
   MqlTradeResult result={};
   bool sent=OrderSend(request,result);
   g_history_dirty=true;
   if(sent && (result.retcode==TRADE_RETCODE_DONE || result.retcode==TRADE_RETCODE_DONE_PARTIAL))
     {
      g_uncertain=false;
      g_status="Fill confirmed; managing SL/TP, break-even and trailing";
      SaveState();
      PrintFormat("Entry confirmed (%s): retcode=%u deal=%I64u lots=%.4f fill=%.*f SL=%.*f TP=%.*f budget=%.2f",
                  g_last_setup,result.retcode,result.deal,result.volume,_Digits,result.price,
                  _Digits,request.sl,_Digits,request.tp,g_expected_risk);
      ManagePositions(now);
     }
   else
     {
      g_uncertain=!DefinitelyNotExecuted(result.retcode);
      g_status=(g_uncertain ? "Entry unconfirmed: persistent order lock" : "Order rejected; waiting for next signal bar");
      SaveState();
      Print("Entry result: sent=",sent," retcode=",result.retcode," ",result.comment,
            "; uncertain lock=",g_uncertain,". State: ",g_key);
     }
  }

bool InputsValid()
  {
   return InpMagic>0 && InpRiskPercent>0.0 && InpRiskPercent<=2.0 &&
          InpMinLotRiskCapPercent>=InpRiskPercent && InpMinLotRiskCapPercent<=3.0 &&
          InpDailyLossPercent>InpRiskPercent && InpDailyLossPercent<=10.0 &&
          InpPeakDrawdownPercent>InpDailyLossPercent && InpPeakDrawdownPercent<=30.0 &&
          InpMaxTradesPerDay>0 && InpMaxConsecutiveLosses>0 && InpCooldownMinutes>=0 &&
          InpMaxLots>0.0 && InpMaxMarginFraction>0.0 && InpMaxMarginFraction<=1.0 &&
          InpRoundTurnCommissionPerLot>=0.0 && InpSlippageReservePrice>=0.0 &&
          InpMaxSpreadPercent>0.0 && InpMaxSpreadATR>0.0 && InpMaxCostToStop>0.0 &&
          InpDeviationPoints>=0 && PeriodSeconds(InpTrendTF)>=PeriodSeconds(InpSignalTF) &&
          InpBandsPeriod>=5 && InpBandsDeviation>0.0 && InpSqueezeLookback>=30 &&
          InpSqueezeRecentBars>=1 && InpSqueezePercentile>0.0 && InpSqueezePercentile<1.0 &&
          InpDonchianBars>=5 && InpPullbackEMA>=2 && InpTrendFastEMA>=2 && InpTrendSlowEMA>InpTrendFastEMA &&
          InpATRPeriod>=2 && InpADXPeriod>=2 && InpRSIPeriod>=2 && InpMinADX>=0.0 && InpMinADX<100.0 &&
          InpMinATRPercent>0.0 && InpMaxATRPercent>InpMinATRPercent && InpShockATRMultiple>1.0 &&
          InpMaxSignalRangeATR>0.0 && InpMaxEntryDriftATR>0.0 &&
          InpStopATR>0.0 && InpMaxStopATR>=InpStopATR && InpRewardRisk>0.0 &&
          InpBreakEvenR>=0.0 && InpTrailStartR>=0.0 && InpTrailATR>0.0 && InpMaxHoldingHours>0 &&
          InpSessionStartHour>=0 && InpSessionStartHour<24 &&
          InpSessionEndHour>InpSessionStartHour && InpSessionEndHour<=24 &&
          InpRolloverAvoidMinutes>=0 && InpRolloverAvoidMinutes<180 &&
          InpNewsMinutesBefore>=0 && InpNewsMinutesAfter>=0 &&
          InpSweepPivotBars>=1 && InpSweepSearchBars>InpSweepPivotBars*2 && InpSweepWindowBars>=1 &&
          InpTP1R>=0.0 && InpTP1ClosePercent>=0.0 && InpTP1ClosePercent<100.0 && InpMinMarginLevel>=0.0 &&
          (InpUseSqueeze || InpUsePullback || InpUseSweep);
  }

int OnInit()
  {
   g_tester=(bool)MQLInfoInteger(MQL_TESTER);
   if(!InputsValid()) { Print("Invalid inputs; review risk, periods, exits and schedule."); return INIT_PARAMETERS_INCORRECT; }
   string base=SymbolInfoString(_Symbol,SYMBOL_CURRENCY_BASE);
   if((base!="BTC" && base!="XBT" && StringFind(_Symbol,"BTC")<0) ||
      SymbolInfoString(_Symbol,SYMBOL_CURRENCY_PROFIT)!="USD")
     { Print("This EA is for a USD-quoted Bitcoin symbol such as BTCUSD (broker suffixes allowed)."); return INIT_FAILED; }
   if(!g_tester && !InpAllowRealAccount &&
      AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_DEMO)
     { Print("Demo account required. Live trading is disabled by default."); return INIT_FAILED; }
   g_key=StringFormat("ABTC1.%I64d.%u.%I64u",AccountInfoInteger(ACCOUNT_LOGIN),ServerHash(),InpMagic);
   if(!g_tester)
     {
      g_instance_file=FileOpen(g_key+".lock",FILE_BIN|FILE_READ|FILE_WRITE);
      if(g_instance_file==INVALID_HANDLE)
        { Print("Cannot acquire instance lock; another EA may be running. Error ",GetLastError()); return INIT_FAILED; }
     }
   if(!LoadState()) { Print("Cannot initialize persistent risk state: ",g_key); return INIT_FAILED; }
   if(StringLen(InpNewsTimes)>0)
     {
      string times[];
      int n=StringSplit(InpNewsTimes,';',times);
      ArrayResize(g_news,n);
      for(int i=0;i<n;i++)
        {
         StringTrimLeft(times[i]); StringTrimRight(times[i]);
         g_news[i]=StringToTime(times[i]);
         if(StringLen(times[i])!=16 || g_news[i]<=0 ||
            TimeToString(g_news[i],TIME_DATE|TIME_MINUTES)!=times[i])
           { Print("Invalid news time; use YYYY.MM.DD HH:MM separated by semicolons."); return INIT_PARAMETERS_INCORRECT; }
        }
     }
   g_trend_fast=iMA(_Symbol,InpTrendTF,InpTrendFastEMA,0,MODE_EMA,PRICE_CLOSE);
   g_trend_slow=iMA(_Symbol,InpTrendTF,InpTrendSlowEMA,0,MODE_EMA,PRICE_CLOSE);
   g_sig_fast=iMA(_Symbol,InpSignalTF,InpTrendFastEMA,0,MODE_EMA,PRICE_CLOSE);
   g_sig_slow=iMA(_Symbol,InpSignalTF,InpTrendSlowEMA,0,MODE_EMA,PRICE_CLOSE);
   g_pullback=iMA(_Symbol,InpSignalTF,InpPullbackEMA,0,MODE_EMA,PRICE_CLOSE);
   g_atr=iATR(_Symbol,InpSignalTF,InpATRPeriod);
   g_adx=iADX(_Symbol,InpSignalTF,InpADXPeriod);
   g_rsi=iRSI(_Symbol,InpSignalTF,InpRSIPeriod,PRICE_CLOSE);
   g_bands=iBands(_Symbol,InpSignalTF,InpBandsPeriod,0,InpBandsDeviation,PRICE_CLOSE);
   if(g_trend_fast==INVALID_HANDLE || g_trend_slow==INVALID_HANDLE || g_sig_fast==INVALID_HANDLE ||
      g_sig_slow==INVALID_HANDLE || g_pullback==INVALID_HANDLE || g_atr==INVALID_HANDLE ||
      g_adx==INVALID_HANDLE || g_rsi==INVALID_HANDLE || g_bands==INVALID_HANDLE) return INIT_FAILED;
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints((ulong)InpDeviationPoints);
   g_trade.SetAsyncMode(false);
   ENUM_SYMBOL_TRADE_EXECUTION execution=(ENUM_SYMBOL_TRADE_EXECUTION)SymbolInfoInteger(_Symbol,SYMBOL_TRADE_EXEMODE);
   if(execution==SYMBOL_TRADE_EXECUTION_INSTANT || execution==SYMBOL_TRADE_EXECUTION_REQUEST)
      g_trade.SetTypeFilling(ORDER_FILLING_FOK);
   else if(!g_trade.SetTypeFillingBySymbol(_Symbol)) return INIT_FAILED;
   g_last_bar=iTime(_Symbol,InpSignalTF,0);
   if(!EventSetTimer(1)) return INIT_FAILED;
   g_ready=true;
   Print("AtlasBTC initialized. Unvalidated strategy. State prefix: ",g_key,
         "; manual news entries: ",ArraySize(g_news),"; all schedule times = broker server.");
   return INIT_SUCCEEDED;
  }

void OnTick()
  {
   if(!g_ready) return;
   datetime now=TimeCurrent();
   UpdateGuards(now);
   ManagePositions(now);
   datetime bar=iTime(_Symbol,InpSignalTF,0);
   if(bar>0 && bar!=g_last_bar)
     { g_last_bar=bar; TryEntry(now,bar); }
   Display();
  }

void OnTimer()
  {
   if(!g_ready) return;
   if(TerminalInfoInteger(TERMINAL_CONNECTED))
     {
      datetime now=(g_tester ? TimeCurrent() : TimeTradeServer());
      if(now>0) { UpdateGuards(now); ManagePositions(now); }
     }
   Display();
  }

void OnTradeTransaction(const MqlTradeTransaction &transaction,
                        const MqlTradeRequest &request,const MqlTradeResult &result)
  {
   g_history_dirty=true;
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   if(g_ready) SaveState();
   int handles[]={g_trend_fast,g_trend_slow,g_sig_fast,g_sig_slow,g_pullback,g_atr,g_adx,g_rsi,g_bands};
   for(int i=0;i<ArraySize(handles);i++)
      if(handles[i]!=INVALID_HANDLE) IndicatorRelease(handles[i]);
   if(g_instance_file!=INVALID_HANDLE) FileClose(g_instance_file);
   Comment("");
  }
