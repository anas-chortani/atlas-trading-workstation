//+------------------------------------------------------------------+
//| SpreadProfile.mq5 - real bid/ask spread profile from tick history |
//| Reads every tick of the last N days (day by day, low memory) and |
//| writes MQL5/Files/<symbol>_spread_profile.csv with, per server    |
//| hour: tick count, mean, median, 95th percentile and max spread    |
//| in USD. Run it on the broker the client will use (Exness, ADSS).  |
//+------------------------------------------------------------------+
#property script_show_inputs
#property version "1.00"

input string InpSymbol = "XAUUSD";
input int    InpDays   = 30;      // calendar days of tick history
input double InpBucket = 0.01;    // histogram resolution in USD

#define BUCKETS 1000              // 0 .. 9.99 USD at 0.01 resolution; wider spreads go to the last bucket

long   hist[24][BUCKETS];
long   counts[24];
double sums[24];
double maxima[24];

double Percentile(const int hour, const double q)
{
   long target = (long)MathCeil(q * counts[hour]);
   long seen = 0;
   for(int b = 0; b < BUCKETS; b++)
   {
      seen += hist[hour][b];
      if(seen >= target) return b * InpBucket;
   }
   return (BUCKETS - 1) * InpBucket;
}

void OnStart()
{
   ArrayInitialize(counts, 0); ArrayInitialize(sums, 0.0); ArrayInitialize(maxima, 0.0);
   for(int h = 0; h < 24; h++) for(int b = 0; b < BUCKETS; b++) hist[h][b] = 0;
   datetime end = TimeCurrent();
   datetime start = end - (datetime)InpDays * 86400;
   long total = 0;
   for(datetime day = start; day < end; day += 86400)
   {
      MqlTick ticks[];
      int n = CopyTicksRange(InpSymbol, ticks, COPY_TICKS_INFO, (ulong)day * 1000, (ulong)MathMin(day + 86400, end) * 1000);
      for(int i = 0; i < n; i++)
      {
         if(ticks[i].bid <= 0 || ticks[i].ask <= 0) continue;
         double spread = ticks[i].ask - ticks[i].bid;
         MqlDateTime t; TimeToStruct(ticks[i].time, t);
         int bucket = (int)MathMin(BUCKETS - 1, MathMax(0, MathRound(spread / InpBucket)));
         hist[t.hour][bucket]++; counts[t.hour]++; sums[t.hour] += spread;
         if(spread > maxima[t.hour]) maxima[t.hour] = spread;
         total++;
      }
   }
   string name = InpSymbol + "_spread_profile.csv";
   int f = FileOpen(name, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(f == INVALID_HANDLE) { Print("SpreadProfile: cannot open ", name); return; }
   FileWrite(f, "server_hour", "ticks", "mean_usd", "median_usd", "p95_usd", "max_usd", "server", "days");
   for(int h = 0; h < 24; h++)
      FileWrite(f, h, counts[h],
                counts[h] ? DoubleToString(sums[h] / counts[h], 3) : "",
                counts[h] ? DoubleToString(Percentile(h, .5), 2) : "",
                counts[h] ? DoubleToString(Percentile(h, .95), 2) : "",
                counts[h] ? DoubleToString(maxima[h], 2) : "",
                AccountInfoString(ACCOUNT_SERVER), InpDays);
   FileClose(f);
   Print("SpreadProfile: ", total, " ticks over ", InpDays, " days written to MQL5/Files/", name);
}
