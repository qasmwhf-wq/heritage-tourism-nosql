# Option 10 — AI-Assisted Development and Human Verification

## Purpose
Optional Similar Visitors Recommendations for the Heritage Tourism Platform. The instructor's revised email (13 November 2026) lists similar-visitor recommendations as optional/bonus.

## AI assistance actually used
ChatGPT assisted with reviewing the supplied version of cli.py, the known booking schema and the project's SKILL.md constraints; designing the rule-based collaborative recommendation heuristic; generating the minimal CLI patch, read-only recommendation module and acceptance tests; and writing this documentation. The development package was generated outside the student's project.

Key user instruction: add Option 10, validate with completed bookings and distinct similar visitors, preserve existing CLI behavior, and do not modify original records or rebuild data.

## Design
- Similarity: another visitor with at least one common completed site.
- Score: number of distinct similar visitors with a completed visit to an eligible site.
- Exclude already completed visited sites and non-completed bookings. Rank by support descending, site ID ascending; at most five.
- MongoDB is the sole data source for this feature. Three projected read queries on this small prototype; no data writes, new indexes, dependencies, graph nodes, Redis keys or new service.
- This is a rule-based recommendation heuristic using synthetic bookings, not a trained AI/ML model. Recommendation quality for real visitors is not established. Cold start, sparse data, fixed similarity rule and scalability remain limitations.

## Changes
- scripts/recommendations.py: pure scoring function, read-only MongoDB adapter and CLI output.
- scripts/test_recommendations.py: independent reference, fixtures, optional live read-only acceptance.
- scripts/cli.py: import, menu entry, dispatch and invalid-option range only. The installer refuses any different baseline, verifies reversible edits, and saves an external backup.
- This document: disclosure and local validation checklist.

## Verification status at package creation
- Package development verification: syntax, isolated offline fixtures, exact reversible CLI patch and installer safety tests. See the package test summary.
- Actual local MongoDB/CLI execution on the student's Windows system: **NOT RUN by the assistant**.
- Student review, approval of the exact code changes and final screenshot capture: **PENDING**.

## Evidence to record after local execution
1. Run from the project root with the existing Python environment: `python scripts\test_recommendations.py --live`.
2. Inspect the actual output of the independent reference comparison, actual Option 10 dispatch, before/after MongoDB collection fingerprints and any failures or unavailable cases.
3. Run `python scripts\cli.py`, select 10 and enter the positive visitor identifier that passed the local test. Capture the actual terminal output.
4. Record the execution date, commands, observed PASS/FAIL/NOT RUN status and screenshot filenames. Do not copy expected results as observed outcomes.
5. Human reviewer: [student who inspected the code and ran the tests]. Actual feedback: [fill after verification].

Do not mark this optional feature implemented and verified in README, the report or presentation until the local acceptance run succeeds. Do not infer performance improvements or real-world recommendation quality from synthetic data.
