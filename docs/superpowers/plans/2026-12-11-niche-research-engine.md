# Niche Research Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkboxes for tracking.

**Goal:** Turn saved trends into reproducible, quota-aware research.
**Architecture:** Separate advanced research specs and evidence snapshots, shared DB and existing provider reservations, existing runner consumes queued research. Read models preserve provider boundaries.
**Tech Stack:** Python 3.11+, SQLAlchemy, FastAPI, FastMCP, React/MUI, SQLite/Postgres.
**Spec:** docs/superpowers/specs/2026-12-11-niche-research-design.md

## Constraints
No new paid service by default. Reuse quota guard, no bypass. Keep 29-day maximum retention, auth, CSV, routing and existing MCP compatible. No unapproved derived YouTube metrics. Google RSS is not arbitrary keyword search. No automatic external LLM data transfer.

## Tasks (ordered)
- [ ] 1. Advanced search and cache: validate query, language, category, duration, order and days; canonical exact spec identity. Tests: different filters do not share cache; fresh identical query returns saved evidence; no HTTP on cache hit. Persist results separately from legacy chart/keyword semantics with original provider records. Run pytest.
- [ ] 2. Research queue: bounded explicit enqueue; worker consumes one job at a time with existing runner lease, durable state and recovery. Tests: duplicate queue, quota exhaustion, persisted results and no silent fallback. Run pytest.
- [ ] 3. Daily discovery and seed hypotheses: Google RSS evidence, seed keyword templates, separate original YouTube results; never label templates as measured demand. Add source-linked research briefs.
- [ ] 4. Optional BigQuery provider: public international top/rising tables, parameterized dates and regions, ADC credentials, maximum bytes billed and explicit local budget, disabled by default; mock tests; no credentials available for real integration validation.
- [ ] 5. Channel registry and comment explorer: original observed channels, exact IDs, bounded comments/uploads with provider quota allowlist; independently scheduled channel polling only if explicitly configured. No growth ranking.
- [ ] 6. Idea laboratory: evidence-linked hypotheses, saved reports and MCP workflows; no embedded LLM without configured approved provider; templates plus external MCP client.
- [ ] 7. Web UI and MCP integration: route /niche-research, research form, queue state, evidence, source links, budget status. Existing browser history and MCP endpoint unchanged. Add tests.
- [ ] 8. Verify and review: pytest, web build, browser CI, inspect diff, publish PR. Alpha access and derived analytics remain gated until actual approval.

## Execution ledger
- Tasks 1–3: advanced search, persistent queue, cache, daily discovery and seed templates implemented; verification pending CI.
- Tasks 4–5: optional BigQuery, retained comments/uploads, channel catalog and opt-in polling implemented; actual cloud credentials unavailable; no external provider calls made.
- Tasks 6–7: user-authored hypotheses, web workspace and MCP tools implemented. Ruling: no automatic LLM synthesis or arbitrary Google keyword requests without approved provider configuration; evidence is original data and hypotheses are explicit. Independent tracking is bounded to recently observed channels, not indefinite registry; retention applies.
- Task 8: CI and review pending; no live production changes. Direct GitHub branch editing used because local repo execution and independent reviewer are unavailable; red-green sequence not witnessed locally.
