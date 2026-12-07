# AI Trading Agent - Forex-first, multi-market research package

Prepared 5 November 2026 for local Windows development with an existing MT5 demo account.

## Files

- `AI_Trading_Agent_Multi_Market_Blueprint.pdf`: 25-page consolidated report, ranked comparison, architecture, technology choices, roadmap and proposed interfaces. Includes a clickable contents page and source index.
- `AI_Trading_Agent_Multi_Market_Blueprint.md`: editable report source.
- `research/technical_findings.md`: indicator, timing, exit and replay research; inspected repository metadata, code and tests.
- `research/risk_execution_findings.md`: portfolio risk, accounting, official MT5 execution and alert research, including rejected wrapper behavior.
- `research/context_findings.md`: calendars/news, earnings, congressional disclosures, agent frameworks and reusable skill research.

The archive contains research documents only. No trading agent was implemented, no third-party packages were installed, no broker connection was opened, and no orders were placed. The original supplied PDF is preserved separately and unchanged.

## Recommended starting milestone

Configurable multi-pair Forex demo discovery -> validated historical dataset -> one documented baseline -> synchronized portfolio replay -> currency-aware risk and ledger journal. Demo execution follows explicit validation gates.

## Evidence boundary

Primary documentation and selected repository files were reviewed. Test files were inspected, not executed. Exact branch metadata can change or disagree with release docs; record the selected release/commit and resolve a Windows dependency lock before adoption. This is not a full security audit, installation compatibility test or profitability validation. Model/data rights and provider access terms are separate from code licenses.
