"""Build the client delivery zip and SHA256SUMS (used by the release workflow)."""
from __future__ import annotations

import argparse
import hashlib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = [
    "README.md",
    "pine/XAUUSD_EMA50_Pullback.pine",
    "mt5/XAUUSD_EMA50_Pullback.mq5",
    "mt5/XAUUSD_EMA50_Pullback.ex5",
    "mt5/ExportBars.mq5",
    "mt5/SpreadProfile.mq5",
    "mt5/BUILD_INFO.txt",
    "backtest/ema50_backtest.py",
    "backtest/fetch_data.py",
    "backtest/data/XAUUSD_M15_last1000_mt5.csv",
    "backtest/data/XAUUSD_M15_year_mt5.csv",
    "backtest/meta_label.py",
    "backtest/strategy_ideas.py",
    "backtest/data/spread_profiles/MetaQuotes-Demo_XAUUSD_30d.csv",
    "tools/deploy_mt5.ps1",
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="dist")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    target = out / "XAUUSD_EMA50_Pullback.zip"
    reports = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "reports").rglob("*") if p.is_file())
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in FILES + reports:
            archive.write(ROOT / name, f"XAUUSD_EMA50_Pullback/{name}")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    (out / "SHA256SUMS.txt").write_text(f"{digest}  {target.name}\n", encoding="utf-8")
    print(f"Built {target} ({len(FILES) + len(reports)} files) sha256={digest}")


if __name__ == "__main__":
    main()
