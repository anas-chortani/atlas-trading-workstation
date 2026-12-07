#property copyright "OpenAI - experimental demo EA"
#property version   "1.01"
#property strict
#property description "EURUSD M5 research EA. No established trading edge or profit guarantee."
#include <Trade/Trade.mqh>

input group "Account and risk"
input ulong  InpMagic = 11092026;
input bool   InpAllowRealAccount = false;
input double InpRiskPercent = 0.25;
input double InpDailyLossPercent = 1.0;
input double InpPeakDrawdownPercent = 5.0;
input int    InpMaxTradesPerDay = 4;
input int    InpMaxConsecutiveLosses = 3;
input int    InpCooldownMinutes = 15;
input double InpMaxLots = 0.10;
input double InpMaxMarginFraction = 0.25;
// true (default, original behaviour) = no entry while ANY account position/order exists.
// false = only positions/orders on this EA's symbol block entries, so AtlasBTC can run on BTCUSD.
input bool   InpRequireFlatAccount = true;

input group "Execution costs - account currency per lot, pips for EURUSD"
input double InpRoundTurnCommissionPerLot = 7.0;
input double InpSlippageReservePipsPerSide = 0.2;
input double InpMaxSpreadPips = 1.2;
input double InpMaxSpreadATR = 0.18;
input double InpMaxCostToStop = 0.35;
input int    InpDeviationPoints = 5;

input group "Closed candle strategy - experimental defaults"
input int    InpTrendFastEMA = 50;
input int    InpTrendSlowEMA = 200;
input int    InpPullbackEMA = 20;
input int    InpATRPeriod = 14;
input int    InpADXPeriod = 14;
input double InpMinADX = 20.0;
input double InpMinATRPips = 2.5;
input double InpMaxATRPips = 15.0;
input double InpStopATR = 1.5;
input double InpMaxStopATR = 2.5;
input double InpRewardRisk = 1.5;
input double InpMaxEntryDriftATR = 0.25;
input int    InpMaxHoldingMinutes = 40;

input group "Schedule - ALL times are broker server time"
input int    InpSessionStartHour = 7;
input int    InpSessionEndHour = 19;
input int    InpFridayEndHour = 16;
input bool   InpCloseAtSessionEnd = true;
// Optional scheduled release times, e.g. "2026.11.10 15:30;2026.11.11 21:00".
// Empty = NO NEWS FILTER. No web/news/AI connection is claimed.
input string InpNewsTimes = "";
input int    InpNewsMinutesBefore = 20;
input int    InpNewsMinutesAfter = 15;

CTrade g_trade;
int g_trend_fast=INVALID_HANDLE, g_trend_slow=INVALID_HANDLE;
int g_pullback=INVALID_HANDLE, g_atr=INVALID_HANDLE, g_adx=INVALID_HANDLE;
int g_instance_file=INVALID_HANDLE;
string g_key="", g_status="Starting";
bool g_tester=false, g_ready=false, g_day_locked=false, g_peak_locked=false;
bool g_uncertain=false, g_history_dirty=true, g_history_ok=false;
datetime g_day=0, g_last_attempt=0, g_last_bar=0, g_last_exit=0;
datetime g_last_history=0, g_last_close_try=0;
double g_day_equity=0.0, g_peak_equity=0.0, g_expected_risk=0.0;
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

bool StateExists(const string suffix)
  {
   return GlobalVariableCheck(g_key+suffix);
  }

double ReadState(const string suffix)
  {
   return GlobalVariableGet(g_key+suffix);
  }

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
      // Partially missing state is NOT a fresh start.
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
     {
      if(PositionGetTicket(i)>0 && IsOurSelectedPosition()) return true;
     }
   return false;
  }

// Group by position identifier: partial fills/exits do not count as extra trades.
// Include entry and exit commission, swap and deal fees in the result.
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
      // Exit deals may carry a manual closing magic; ownership comes from entry.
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
   // Sort by close time, then count the most recent completed losses TODAY.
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
   // Check the previous day's loss BEFORE resetting the new day's baseline.
   if(!g_day_locked && equity<=g_day_equity*(1.0-InpDailyLossPercent/100.0))
     { g_day_locked=true; changed=true; }
   if(equity>g_peak_equity) { g_peak_equity=equity; changed=true; }
   if(!g_peak_locked && equity<=g_peak_equity*(1.0-InpPeakDrawdownPercent/100.0))
     { g_peak_locked=true; changed=true; }
   if(DayStart(now)>g_day)
     {
      // An unclosed, loss-locked position must stay locked through midnight.
      bool carry_liquidation=g_day_locked && HasOwnedPosition();
      g_day=DayStart(now); g_day_equity=equity;
      g_day_locked=carry_liquidation; g_history_dirty=true; changed=true;
     }
   if(RefreshHistory(now) && g_losses>=InpMaxConsecutiveLosses && !g_day_locked)
     { g_day_locked=true; changed=true; }
   if(changed) SaveState();
  }

bool SessionOpen(const datetime now)
  {
   MqlDateTime t;
   TimeToStruct(now,t);
   if(t.day_of_week==0 || t.day_of_week==6) return false;
   int end=(t.day_of_week==5 ? MathMin(InpSessionEndHour,InpFridayEndHour) : InpSessionEndHour);
   return t.hour>=InpSessionStartHour && t.hour<end;
  }

bool NewsBlocked(const datetime now)
  {
   for(int i=0;i<ArraySize(g_news);i++)
      if(now>=g_news[i]-InpNewsMinutesBefore*60 && now<=g_news[i]+InpNewsMinutesAfter*60)
         return true;
   return false;
  }

double PipSize()
  {
   return (_Digits==3 || _Digits==5) ? 10.0*_Point : _Point;
  }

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

void Display()
  {
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   double daily=(g_day_equity>0.0 ? 100.0*(g_day_equity-equity)/g_day_equity : 0.0);
   double dd=(g_peak_equity>0.0 ? 100.0*(g_peak_equity-equity)/g_peak_equity : 0.0);
   Comment("SelectiveScalper 1.01 | EURUSD M5 | experimental\n",
           "Status: ",g_status,"\n",
           "Equity: ",DoubleToString(equity,2)," ",AccountInfoString(ACCOUNT_CURRENCY),
           " | Risk budget: ",DoubleToString(equity*InpRiskPercent/100.0,2),"\n",
           "Day equity loss: ",DoubleToString(daily,2),"% | Peak DD: ",DoubleToString(dd,2),"%\n",
           "Entries today: ",g_entries,"/",InpMaxTradesPerDay," | Consecutive losses today: ",g_losses,"\n",
           "News blackout entries: ",ArraySize(g_news)," (manual schedule)\n",
           "Server time: ",TimeToString(TimeCurrent(),TIME_DATE|TIME_SECONDS),"\n",
           "State prefix: ",g_key);
  }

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

void ManagePositions(const datetime now)
  {
   // This runs before all signal/spread/session gates. Broker SL/TP stay active.
   for(int i=PositionsTotal()-1;i>=0;i--)
     {
      ulong ticket=PositionGetTicket(i);
      if(ticket==0 || !IsOurSelectedPosition()) continue;
      string reason="";
      double sl=PositionGetDouble(POSITION_SL), tp=PositionGetDouble(POSITION_TP);
      double entry=PositionGetDouble(POSITION_PRICE_OPEN);
      double volume=PositionGetDouble(POSITION_VOLUME);
      ENUM_POSITION_TYPE type=(ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE);
      if(g_peak_locked || g_day_locked) reason="Equity/loss lock";
      else if(sl<=0.0 || tp<=0.0) reason="Missing broker SL/TP";
      else if((type==POSITION_TYPE_BUY && sl>=entry) ||
              (type==POSITION_TYPE_SELL && sl<=entry)) reason="Invalid stop direction";
      else if(g_expected_risk>0.0)
        {
         double pnl=0.0;
         ENUM_ORDER_TYPE order=(type==POSITION_TYPE_BUY ? ORDER_TYPE_BUY : ORDER_TYPE_SELL);
         if(!OrderCalcProfit(order,_Symbol,volume,entry,sl,pnl)) reason="Cannot verify fill risk";
         else if(MathAbs(pnl)+volume*InpRoundTurnCommissionPerLot>g_expected_risk*1.10)
            reason="Actual fill exceeds risk budget";
        }
      if(reason=="" && now-(datetime)PositionGetInteger(POSITION_TIME)>=InpMaxHoldingMinutes*60)
         reason="Maximum holding time";
      if(reason=="" && InpCloseAtSessionEnd && !SessionOpen(now)) reason="Session ended";
      if(reason!="")
        {
         g_status=reason;
         if(now-g_last_close_try>=5)
           { g_last_close_try=now; CloseOwned(ticket,reason); }
        }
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
   // Dedicated account/symbol: prevents adding to netting or other-strategy exposure.
   if(InpRequireFlatAccount && (PositionsTotal()>0 || OrdersTotal()>0))
     { g_status="An account position/order already exists"; return false; }
   for(int i=PositionsTotal()-1;i>=0;i--)
      if(PositionGetTicket(i)>0 && PositionGetString(POSITION_SYMBOL)==_Symbol)
        { g_status="A position on this symbol already exists"; return false; }
   for(int i=OrdersTotal()-1;i>=0;i--)
     {
      ulong order_ticket=OrderGetTicket(i);
      if(order_ticket>0 && OrderGetString(ORDER_SYMBOL)==_Symbol)
        { g_status="An order on this symbol already exists"; return false; }
     }
   if(!SessionOpen(now)) { g_status="Outside server-time session"; return false; }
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

// Returns BUY=1, SELL=-1, no qualified signal=0. No forming-bar indicators.
int Signal(double &atr,double &swing,const MqlTick &tick)
  {
   g_status="No qualifying closed-candle setup";
   if(BarsCalculated(g_trend_slow)<InpTrendSlowEMA+20 || BarsCalculated(g_pullback)<InpPullbackEMA+20)
     { g_status="Waiting for M15/M5 indicator warm-up"; return 0; }
   MqlRates bars[];
   ArraySetAsSeries(bars,true);
   if(CopyRates(_Symbol,PERIOD_M5,1,4,bars)!=4) return 0;
   double fast,fast_prev,slow,ema1,ema2,adx,plus,minus;
   if(!GetBuffer(g_trend_fast,0,1,fast) || !GetBuffer(g_trend_fast,0,4,fast_prev) ||
      !GetBuffer(g_trend_slow,0,1,slow) || !GetBuffer(g_pullback,0,1,ema1) ||
      !GetBuffer(g_pullback,0,2,ema2) || !GetBuffer(g_atr,0,1,atr) ||
      !GetBuffer(g_adx,0,1,adx) || !GetBuffer(g_adx,1,1,plus) || !GetBuffer(g_adx,2,1,minus))
     { g_status="Indicator data unavailable"; return 0; }
   double pip=PipSize(), spread=tick.ask-tick.bid;
   if(atr<InpMinATRPips*pip || atr>InpMaxATRPips*pip)
     { g_status="Volatility outside allowed range"; return 0; }
   if(spread>InpMaxSpreadPips*pip || spread>InpMaxSpreadATR*atr)
     { g_status="Spread too expensive for volatility"; return 0; }
   double range=bars[0].high-bars[0].low;
   if(adx<InpMinADX || range<=0.0 || range>1.8*atr ||
      MathAbs(bars[0].close-bars[0].open)<0.35*range) return 0;
   // Prior completed candle touched the EMA; latest candle confirms resumption.
   bool buy=fast>slow && fast>fast_prev && plus>minus &&
            bars[1].low<=ema2+0.10*atr && bars[1].close>=ema2-0.50*atr &&
            bars[0].close>ema1 && bars[0].close>bars[0].open &&
            bars[0].close>bars[1].high && bars[0].close>=bars[0].low+0.65*range;
   bool sell=fast<slow && fast<fast_prev && minus>plus &&
             bars[1].high>=ema2-0.10*atr && bars[1].close<=ema2+0.50*atr &&
             bars[0].close<ema1 && bars[0].close<bars[0].open &&
             bars[0].close<bars[1].low && bars[0].close<=bars[0].high-0.65*range;
   // Charts use Bid: compare Bid for drift for both directions, not Ask.
   if(MathAbs(tick.bid-bars[0].close)>InpMaxEntryDriftATR*atr)
     { g_status="Entry moved too far from signal close"; return 0; }
   if(buy) { swing=MathMin(bars[0].low,bars[1].low); return 1; }
   if(sell) { swing=MathMax(bars[0].high,bars[1].high)+spread; return -1; }
   return 0;
  }

bool MakeOrder(const int direction,const double atr,const double swing,const MqlTick &tick,
               MqlTradeRequest &request)
  {
   bool buy=direction>0;
   double entry=(buy ? tick.ask : tick.bid);
   double tick_size=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   double min_gap=(double)SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL)*_Point+2.0*tick_size;
   double distance=MathMax(InpStopATR*atr,(buy ? entry-swing : swing-entry)+0.10*atr);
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
   double slip_distance=MathMax(InpSlippageReservePipsPerSide*PipSize(),InpDeviationPoints*_Point);
   if(!OrderCalcProfit(type,_Symbol,min_lot,entry,entry+(buy ? -1.0 : 1.0)*2.0*slip_distance,slip_ref) ||
      !OrderCalcProfit(type,_Symbol,min_lot,entry,(buy ? tick.bid : tick.ask),spread_ref)) return false;
   double commission=min_lot*InpRoundTurnCommissionPerLot;
   // Spread is already inside entry-to-SL loss. Add only commission/slippage to risk.
   double risk_per_lot=(MathAbs(loss_ref)+MathAbs(slip_ref)+commission)/min_lot;
   double cost=MathAbs(spread_ref)+MathAbs(slip_ref)+commission;
   if(cost/MathAbs(loss_ref)>InpMaxCostToStop)
     { g_status="Estimated trading costs too large versus stop"; return false; }
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   double risk_budget=equity*InpRiskPercent/100.0;
   double remaining_daily=equity-g_day_equity*(1.0-InpDailyLossPercent/100.0);
   double remaining_peak=equity-g_peak_equity*(1.0-InpPeakDrawdownPercent/100.0);
   risk_budget=MathMin(risk_budget,MathMin(remaining_daily,remaining_peak)*0.90);
   if(risk_budget<=0.0) return false;
   double lots=NormalizeDouble(MathFloor(MathMin(max_lot,risk_budget/risk_per_lot)/step+1e-9)*step,8);
   if(lots<min_lot-1e-9 || lots*risk_per_lot>risk_budget+0.000001)
     { g_status="Minimum lot exceeds risk budget: skipping"; return false; }
   double margin=0.0;
   if(!OrderCalcMargin(type,_Symbol,lots,entry,margin) ||
      margin>AccountInfoDouble(ACCOUNT_MARGIN_FREE)*InpMaxMarginFraction)
     { g_status="Margin reserve would be exceeded"; return false; }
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
   else
     {
      // RETURN can leave a remainder working. Keep this EA market/FOK/IOC only.
      g_status="Broker lacks supported FOK/IOC filling"; return false;
     }
   request.comment="SelectiveScalper-v1";
   MqlTradeCheckResult check={};
   if(!OrderCheck(request,check) || (check.retcode!=0 && check.retcode!=TRADE_RETCODE_DONE))
     { g_status="OrderCheck refused: "+check.comment; Print(g_status," (",check.retcode,")"); return false; }
   g_expected_risk=risk_budget;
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
   // Only the first seconds after a new candle can enter. No mid-bar attachment entries.
   if(now-bar>15) { g_status="Signal entry window passed"; return; }
   MqlTick tick;
   if(!SymbolInfoTick(_Symbol,tick) || tick.ask<=tick.bid || tick.bid<=0.0 ||
      tick.time>now+2 || now-tick.time>3)
     { g_status="Invalid/stale executable quote"; return; }
   double atr=0.0,swing=0.0;
   int direction=Signal(atr,swing,tick);
   if(direction==0) return;
   MqlTradeRequest request={};
   if(!MakeOrder(direction,atr,swing,tick,request)) return;
   // Persist BEFORE sending: crashes/timeouts must never cause blind resubmission.
   g_last_attempt=bar; g_uncertain=true;
   if(!SaveState()) return;
   MqlTradeResult result={};
   bool sent=OrderSend(request,result);
   g_history_dirty=true;
   if(sent && (result.retcode==TRADE_RETCODE_DONE || result.retcode==TRADE_RETCODE_DONE_PARTIAL))
     {
      g_uncertain=false;
      g_status="Fill confirmed; monitoring broker SL/TP and risk";
      SaveState();
      PrintFormat("Entry confirmed: retcode=%u deal=%I64u order=%I64u lots=%.4f fill=%.*f SL=%.*f TP=%.*f budget=%.2f",
                  result.retcode,result.deal,result.order,result.volume,_Digits,result.price,
                  _Digits,request.sl,_Digits,request.tp,g_expected_risk);
      ManagePositions(now);
     }
   else
     {
      // A definite rejection may try a NEW signal bar; never resubmit this bar.
      // Timeout, connection errors and a merely PLACED request remain locked.
      g_uncertain=!DefinitelyNotExecuted(result.retcode);
      g_status=(g_uncertain ? "Entry unconfirmed: persistent order lock" : "Order rejected; waiting for next signal bar");
      SaveState();
      Print("Entry result: sent=",sent," retcode=",result.retcode," ",result.comment,
            "; uncertain lock=",g_uncertain,". State: ",g_key);
     }
  }

bool InputsValid()
  {
   return InpMagic>0 && InpRiskPercent>0.0 && InpRiskPercent<=1.0 &&
          InpDailyLossPercent>InpRiskPercent && InpDailyLossPercent<=5.0 &&
          InpPeakDrawdownPercent>InpDailyLossPercent && InpPeakDrawdownPercent<=20.0 &&
          InpMaxTradesPerDay>0 && InpMaxConsecutiveLosses>0 && InpCooldownMinutes>=0 &&
          InpMaxLots>0.0 && InpMaxMarginFraction>0.0 && InpMaxMarginFraction<=1.0 &&
          InpRoundTurnCommissionPerLot>=0.0 && InpSlippageReservePipsPerSide>=0.0 &&
          InpMaxSpreadPips>0.0 && InpMaxSpreadATR>0.0 && InpMaxCostToStop>0.0 &&
          InpDeviationPoints>=0 && InpTrendFastEMA>=2 && InpTrendSlowEMA>InpTrendFastEMA &&
          InpPullbackEMA>=2 && InpATRPeriod>=2 && InpADXPeriod>=2 &&
          InpMinADX>0.0 && InpMinADX<100.0 && InpMinATRPips>0.0 &&
          InpMaxATRPips>InpMinATRPips && InpStopATR>0.0 && InpMaxStopATR>=InpStopATR &&
          InpRewardRisk>0.0 && InpMaxEntryDriftATR>0.0 && InpMaxHoldingMinutes>0 &&
          InpSessionStartHour>=0 && InpSessionStartHour<24 &&
          InpSessionEndHour>InpSessionStartHour && InpSessionEndHour<=24 &&
          InpFridayEndHour>InpSessionStartHour && InpFridayEndHour<=24 &&
          InpNewsMinutesBefore>=0 && InpNewsMinutesAfter>=0;
  }

int OnInit()
  {
   g_tester=(bool)MQLInfoInteger(MQL_TESTER);
   if(!InputsValid()) { Print("Invalid inputs; review risk, periods and session."); return INIT_PARAMETERS_INCORRECT; }
   if(SymbolInfoString(_Symbol,SYMBOL_CURRENCY_BASE)!="EUR" ||
      SymbolInfoString(_Symbol,SYMBOL_CURRENCY_PROFIT)!="USD" ||
      SymbolInfoInteger(_Symbol,SYMBOL_CHART_MODE)!=SYMBOL_CHART_MODE_BID)
     { Print("This version is for Bid-based EURUSD (broker suffixes allowed)."); return INIT_FAILED; }
   if(!g_tester && !InpAllowRealAccount &&
      AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_DEMO)
     { Print("Demo account required. Live trading is disabled by default."); return INIT_FAILED; }
   g_key=StringFormat("SS1.%I64d.%u.%I64u",AccountInfoInteger(ACCOUNT_LOGIN),ServerHash(),InpMagic);
   if(!g_tester)
     {
      // Exclusive handle prevents duplicate instances with this account/magic.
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
   g_trend_fast=iMA(_Symbol,PERIOD_M15,InpTrendFastEMA,0,MODE_EMA,PRICE_CLOSE);
   g_trend_slow=iMA(_Symbol,PERIOD_M15,InpTrendSlowEMA,0,MODE_EMA,PRICE_CLOSE);
   g_pullback=iMA(_Symbol,PERIOD_M5,InpPullbackEMA,0,MODE_EMA,PRICE_CLOSE);
   g_atr=iATR(_Symbol,PERIOD_M5,InpATRPeriod);
   g_adx=iADX(_Symbol,PERIOD_M5,InpADXPeriod);
   if(g_trend_fast==INVALID_HANDLE || g_trend_slow==INVALID_HANDLE ||
      g_pullback==INVALID_HANDLE || g_atr==INVALID_HANDLE || g_adx==INVALID_HANDLE) return INIT_FAILED;
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints((ulong)InpDeviationPoints);
   g_trade.SetAsyncMode(false);
   ENUM_SYMBOL_TRADE_EXECUTION execution=(ENUM_SYMBOL_TRADE_EXECUTION)SymbolInfoInteger(_Symbol,SYMBOL_TRADE_EXEMODE);
   if(execution==SYMBOL_TRADE_EXECUTION_INSTANT || execution==SYMBOL_TRADE_EXECUTION_REQUEST)
      g_trade.SetTypeFilling(ORDER_FILLING_FOK);
   else if(!g_trade.SetTypeFillingBySymbol(_Symbol)) return INIT_FAILED;
   g_last_bar=iTime(_Symbol,PERIOD_M5,0);
   if(!EventSetTimer(1)) return INIT_FAILED;
   g_ready=true;
   Print("SelectiveScalper initialized. Unvalidated strategy. State prefix: ",g_key,
         "; manual news entries: ",ArraySize(g_news),"; all schedule times = broker server.");
   return INIT_SUCCEEDED;
  }

void OnTick()
  {
   if(!g_ready) return;
   datetime now=TimeCurrent();
   UpdateGuards(now);
   ManagePositions(now);
   datetime bar=iTime(_Symbol,PERIOD_M5,0);
   if(bar>0 && bar!=g_last_bar)
     { g_last_bar=bar; TryEntry(now,bar); }
   Display();
  }

void OnTimer()
  {
   if(!g_ready) return;
   // Deadline/risk management does not require a new EURUSD tick. Entries do.
   // TimeTradeServer estimates server time; broker execution can still fail/offline.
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
   if(g_trend_fast!=INVALID_HANDLE) IndicatorRelease(g_trend_fast);
   if(g_trend_slow!=INVALID_HANDLE) IndicatorRelease(g_trend_slow);
   if(g_pullback!=INVALID_HANDLE) IndicatorRelease(g_pullback);
   if(g_atr!=INVALID_HANDLE) IndicatorRelease(g_atr);
   if(g_adx!=INVALID_HANDLE) IndicatorRelease(g_adx);
   if(g_instance_file!=INVALID_HANDLE) FileClose(g_instance_file);
   Comment("");
  }
