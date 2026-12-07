"""Deliverable audit, run in CI and before every release.

Fails (exit 1) when:
  - any MQL5 file imports a DLL or contains recovery-sizing logic,
  - an order call is sent without SL and TP arguments,
  - the compiled .ex5 is missing or was built from a different .mq5 (BUILD_INFO hash),
  - the Pine script is not v6, repaints with lookahead, or lacks SL/TP exits and alerts.
"""
from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EA = ROOT / "mt5" / "XAUUSD_EMA50_Pullback.mq5"
EX5 = ROOT / "mt5" / "XAUUSD_EMA50_Pullback.ex5"
BUILD = ROOT / "mt5" / "BUILD_INFO.txt"
PINE = ROOT / "pine" / "XAUUSD_EMA50_Pullback.pine"


def source_hash(path):
    # Line endings are normalised so a Windows checkout and a Linux runner agree.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def main():
    problems = []
    for mq in sorted((ROOT / "mt5").glob("*.mq5")):
        text = mq.read_text(encoding="utf-8")
        if re.search(r"#import|\.dll\b", text, re.I):
            problems.append(f"{mq.name}: DLL import found")
        if re.search(r"martingale|\bgrid\b|averag|recover", text, re.I):
            problems.append(f"{mq.name}: recovery/grid wording or logic found")
        if mq != EA and re.search(r"OrderSend|CTrade|PositionClose|\btrade\.", text):
            problems.append(f"{mq.name}: helper scripts must be read-only (trading call found)")
    ea = EA.read_text(encoding="utf-8")
    calls = re.findall(r"trade\.(Buy|Sell)\(([^)]*)\)", ea)
    if not calls:
        problems.append("EA: no order calls found")
    for side, args in calls:
        parts = [p.strip() for p in args.split(",")]
        if len(parts) != 6 or parts[3] != "sl" or parts[4] != "tp":
            problems.append(f"EA: trade.{side} without broker-side sl/tp: {args}")
    if "OrderSend(" in ea:
        problems.append("EA: raw OrderSend found; use the audited trade.Buy/Sell calls")
    if not EX5.exists():
        problems.append("EA: compiled .ex5 is missing")
    if not BUILD.exists():
        problems.append("EA: BUILD_INFO.txt is missing")
    else:
        recorded = dict(line.split("=", 1) for line in BUILD.read_text(encoding="utf-8").splitlines() if "=" in line)
        if recorded.get("source_sha256") != source_hash(EA):
            problems.append("EA: .ex5 was compiled from a different .mq5 - recompile and run tools/deploy_mt5.ps1 -UpdateBuildInfo")
        if recorded.get("compile_result", "").strip() != "0 errors, 0 warnings":
            problems.append("EA: last compile was not clean")
    pine = PINE.read_text(encoding="utf-8")
    if not pine.startswith("//@version=6"):
        problems.append("Pine: not version 6")
    if "lookahead_on" in pine or "request.security" in pine:
        problems.append("Pine: higher-timeframe requests/lookahead are not allowed (repainting risk)")
    for token in ("strategy.exit", "alert(", "label.new", "line.new"):
        if token not in pine:
            problems.append(f"Pine: missing {token}")
    if problems:
        print("AUDIT FAILED")
        for p in problems:
            print(" -", p)
        return 1
    print(f"AUDIT OK: {len(calls)} order calls with broker-side SL/TP, no DLL, .ex5 matches source, Pine v6 clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
