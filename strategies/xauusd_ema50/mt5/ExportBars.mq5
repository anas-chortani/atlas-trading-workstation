//+------------------------------------------------------------------+
//| ExportBars.mq5 - writes the last N COMPLETED bars of a symbol to  |
//| MQL5/Files/<symbol>_<tf>_last<N>.csv (broker SERVER time,       |
//| bid OHLC and the bar's spread in USD) for the Python backtester.  |
//+------------------------------------------------------------------+
#property script_show_inputs
#property version "1.00"

input string          InpSymbol    = "XAUUSD";
input ENUM_TIMEFRAMES InpTimeframe = PERIOD_M15;
input int             InpBars      = 1000;

void OnStart()
{
   MqlRates rates[];
   ArraySetAsSeries(rates, false);
   int copied = CopyRates(InpSymbol, InpTimeframe, 1, InpBars, rates); // start at 1: skip the forming bar
   if(copied != InpBars)
   {
      Print("ExportBars: only ", copied, " bars available (", GetLastError(), ")");
      if(copied <= 0) return;
   }
   double point = SymbolInfoDouble(InpSymbol, SYMBOL_POINT);
   string name = StringFormat("%s_%s_last%d.csv", InpSymbol, StringSubstr(EnumToString(InpTimeframe), 7), InpBars);
   int h = FileOpen(name, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(h == INVALID_HANDLE) { Print("ExportBars: cannot open ", name); return; }
   FileWrite(h, "time_server", "open", "high", "low", "close", "spread_usd");
   for(int i = 0; i < copied; i++)
      FileWrite(h, TimeToString(rates[i].time, TIME_DATE | TIME_MINUTES),
                DoubleToString(rates[i].open, 2), DoubleToString(rates[i].high, 2),
                DoubleToString(rates[i].low, 2), DoubleToString(rates[i].close, 2),
                DoubleToString(rates[i].spread * point, 2));
   FileClose(h);
   Print("ExportBars: wrote ", copied, " bars to MQL5/Files/", name, " server=", AccountInfoString(ACCOUNT_SERVER));
}
