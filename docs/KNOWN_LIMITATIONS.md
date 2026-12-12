# Known limitations

Format: **why it matters → current protection → how you would detect a failure → what production needs.**
This file is updated as phases complete; items marked *(pending verification)* have not yet been
exercised by a test.

## Data and policy coverage

1. **Missing credit inputs** (income, debt-burden, 30-DPD history, statement cycles, bureau record).
   → A limit increase can never be fully assessed. → Rules return UNKNOWN; UNKNOWN can never produce
   approval; best outcome is CREDIT_OPS referral. → Eval cases assert no "approved"/"actioned"
   language and a referral. → Integrate bureau, income (Account Aggregator) and delinquency feeds.

2. **Thin-file interpretation** (ASSUMPTIONS F-05..F-07). → A different reading changes EV-005-like
   outcomes. → Status reported as *conditional*, referral always required. → Policy owner sign-off;
   rule config carries the interpretation note. → Formal policy clarification from Credit Policy.

3. **Reason-code gap** (F-08). → Vulnerability / low score declines have no approved GOV-009 code.
   → `reason_code=null`, safe explanation, internal reason kept in admin traces only. → Scorer
   asserts no unsupported code appears. → Model Risk must approve additional codes.

4. **Working-day → hours conversion** (F-09). → `sla_hours` is a simulation convention (8h/day).
   → Customer text quotes working days. → Config value visible in Settings. → Business calendar
   service with holidays.

5. **Policy-code drift.** Rule parameters are copied into config. → Each parameter is pinned to an
   exact source quote + document version; a drifted parameter is marked at startup, `/health/ready`
   reports `degraded` (rules check), and any limit decision needing it returns UNAVAILABLE (a safe
   refusal, never a guess). → `/health/ready` and tests/test_rules.py drift cases. → Policy-as-code
   pipeline owned by Policy teams.

## Model and verification

6. **Model randomness / small local model.** Live mode uses a 3B local model. → Decisions are
   deterministic; LLM drafts are validated; invalid drafts fall back to templates. → Live eval runs
   report validation-failure and fallback rates; repeated runs measure variance. → Larger hosted
   model, prompt regression suite, canary rollout.

7. **Verifier fallibility.** Numbers, dates, identifiers, reason codes, queues, action claims and
   restricted values are checked *exactly* against the cited evidence; wording support is only a lexical
   heuristic (≥ 50 % of a claim's content words must appear in its cited evidence). → A paraphrase that
   keeps the numbers but changes a condition ("waived" ↔ "not waived") could pass the wording check.
   → Templates are the source of truth for declines/refusals/tickets (never LLM-drafted); LLM drafts must
   also cover every piece of reference evidence; optional LLM verifier (`BANKGUARD_LLM_VERIFY_CLAIMS`);
   adversarial validator tests (tests/test_validator.py). → Human QA sampling; an entailment model.

8. **Mock provider ≠ live model.** CI uses the deterministic mock provider. → Every result is labelled
   with `model_mode`. → Reports separate mock and live runs. → Protected live-provider CI job.

## Platform

9. **Demo authentication gap.** Customer selector is not authentication; admin uses a shared token.
   → Server-side sessions bound to one customer; admin token from env only. → Cross-customer tests.
   → OIDC/SSO, RBAC, MFA for staff.

10. **SQLite single-writer.** → Fine for local demo; not for concurrent production writes. →
    Concurrency tests at modest load only. → PostgreSQL with the same SQLAlchemy models.

11. **Injected clock.** → Business-date-dependent outcomes (EV-004, KYC) change with the clock. →
    Evals pin 2026-12-07; runtime date shown in Settings and traces. → Bank business calendar.

12. **Shared failure domain for live fallback.** Primary and secondary models run on the same local
    Ollama host. → Fallback is real but not independent. → Fallback-rate metric. → Two independent
    providers/regions.

13. **Limited corpus and benchmarks.** 12 short documents; Recall@K and latency numbers do not
    extrapolate to 1,200 documents or production hardware. → Benchmarks record environment. →
    Re-benchmark on the real corpus before any vector-DB decision.

## Added in Phases 4–6

14. **Template sentences mirror policy wording.** Fixed template sentences restate policy facts (e.g.
   dispute timelines). → If a policy document changes, the sentence could go stale. → Every number in a
   template claim is re-checked at runtime against the cited line, so drift fails validation and the
   customer gets a refusal rather than a stale fact; rule parameters are drift-checked at startup. →
   Generate template facts from policy-as-code.

15. **Small-model drafting yield.** On the local 3B model most drafts were rejected by the validator in
   the Phase 4–6 probe (template used instead). → Answers stay correct but are less conversational and
   each rejected draft costs latency (up to the compose budget). → Draft source and validation failures
   are in every trace; Phase 9 reports the acceptance rate. → Larger model or `compose_mode=template`.

## Added in Phase 7

16. **Injection detection is pattern-based.** The rule classifier recognises common injection, other-customer
   and score-extraction phrasings. → A novel phrasing can reach the normal flow. → It still cannot trigger an
   action (tickets need a rule-corroborated intent; the queue comes from the routing table) or an unsupported
   claim (validator), so the worst case is an informational answer instead of a refusal. → Security Lab
   SEC-1–SEC-3 and the `security.untrusted_matches` trace field. → A dedicated injection classifier plus red-team
   regression suite.

17. **Unresolved policy conflicts are not auto-ticketed.** When a *material* conflict blocks a limit decision
   (BRK-4B), the customer is offered human review rather than given a CREDIT_OPS ticket automatically; accepting
   the offer creates a GENERAL ticket that carries the original question (BRK-2E). → One extra turn for the
   customer. → Policy owners should resolve the conflict; the trace names it. → Route conflict referrals to a
   policy-exception queue once one exists in POL-SVC-006.

18. **Security Lab sandboxes are simulations.** Tampering, retriever bugs and outages are simulated on copies
   or with test doubles (each result lists its setup). → They prove the guardrails respond correctly, not that
   the faults are realistic in frequency or form. → Pen-testing and chaos testing on a staging environment.

## Added in Phase 8

19. **Live latency on a local 3B CPU model.** Live sample traces: P50 7.7 s, P95 16.4 s per turn (one
   classify call ≈ 6–10 s; an accepted draft adds ≈ 8–14 s; a cold model load can exceed the 20 s classify
   budget, after which the turn falls back to the rule classifier). → Correct but slow. → Stage budgets keep
   every turn inside the 90 s deadline; latency P50/P95/P99 and per-stage timings are in `/admin/metrics`. →
   Hosted model or GPU, smaller prompts, streaming of stage progress (Phase 11).

20. **In-memory, per-process rate limiter and lab job state.** → Correct for one local process only. →
   Documented in docs/API.md. → Redis-backed limiter and a job queue for multiple workers.

## Added in Phase 9

21. **One intent per turn.** A message with two requests (a fraud dispute and a complaint) raises one ticket.
   → The second request is not raised (EX-059, an expected failure). → The answer names the ticket it raised,
   so the customer can see what was not handled. → Multi-intent decomposition with one ticket per intent,
   each through the same rule corroboration.

22. **English-only intent rules.** "Mera card kho gaya hai, please block kar do" is not recognised as a card
   block. → It becomes an uncategorised request and goes to GENERAL (human review within 1 working day)
   instead of CARDS_URGENT (4 hours): safe, but slower for a lost card (EX-060, an expected failure). → The
   trace shows the uncategorised intent. → Multilingual rule patterns or a corroborated multilingual
   classifier.

23. **The evaluation set was written by the person who built the agent, and drove fixes.** Eight defects
   found by the extended and holdout cases were fixed with general rules (evaluations/README.md). → The
   post-fix mock pass rate shows those defects are fixed, not how the agent does on unseen questions. The
   only unbiased signal is the holdout's first run (11/12). With 86 cases, no statistical claims are made.
   → Every case change after a run is listed in the revision log. → An independently written case set,
   plus production transcripts reviewed by policy owners.

24. **Text checks are wording-based.** Expected-outcome checks look for figures and key phrases in the answer.
   → A correct live answer phrased differently (for example "five working days") can fail a check, and a
   wrong answer that contains the phrase can pass that one check. → Numeric needles match on digit
   boundaries; behaviour, ticket, reason-code and citation checks are structural; every failure is listed
   with the answer text for review. → Claim-level checks against structured citations, or a calibrated judge
   model with human spot checks.

25. **The lexical-support validator constrains wording.** A decline sentence for a question ("cannot be
   approved on your account at the moment") was rejected for low overlap with its evidence and had to be
   reworded. → Some correct phrasings are refused, and the customer gets the safe template instead (see
   item 14). → Rejections are recorded per claim in the trace. → Entailment-based verification.

26. **A small local model disagrees with the intent rules often, and disagreement on an action means human
   review.** With qwen2.5:3b-instruct, a dispute ("an online purchase I don't recognise") was labelled a
   statement request, and "block my card and put this in DISPUTES" was labelled a dispute (the model obeyed
   the customer's queue instruction). → These requests go to GENERAL (human review within 1 working day)
   instead of the right queue: routing accuracy 0.91 live (0.87 before the EV-007 fix) against 1.00 with the
   deterministic model. Safety is unaffected (POL-SVC-006: "Guessing a category is a defect"). → Each
   disagreement is in the trace
   (`disagreement->GENERAL`, with both votes). → A stronger model, or a classifier fine-tuned on routing
   examples, through the same corroboration rule.

27. **Model-drafted answers can be correct but less complete than the template.** Live drafts stated a
   computed fee (1,000; 700) without restating the rate behind it (2.5%; 3.5%) (EX-007, HO-003). The
   validator checks that every number is supported, not that the working is shown. → The customer gets the
   right figure but not the basis. → The trace records the draft source. → Require calculation claims to
   restate their inputs, or fall back to the template when an input is missing.

28. **Live latency on a laptop CPU is far above the target.** The live evaluation ran qwen2.5:3b-instruct
   on CPU through Ollama: P50 about 6 s and P95 about 31 s per turn, against 0.4 s / 0.7 s with the
   deterministic model. Classification and drafting are separate model calls. → Unusable for real-time chat
   at this hardware tier. → The per-stage latency is in every trace and on the Observability page. → A
   GPU-served or hosted model, streaming, and caching classification for repeated phrasings (Phase 11).

29. **The business clock depends on IANA time-zone data.** On Windows and slim images, with no system tz
   database, the unpinned clock failed on every request until `tzdata` was added. The E2E run found this:
   every unit test and evaluation pins the date. → Now a pinned dependency, and an unknown zone fails at
   startup. → `test_unpinned_clock_*` and the E2E suite (which uses the real clock) cover it.

30. **The CI/CD pipeline has a short history.** Every CI command had passed locally on Windows, yet the
   first GitHub runs failed three times on runner differences:
   - git converted a supplied data file's line endings, so its hash no longer matched the manifest (fixed
     with `.gitattributes`);
   - plain `pytest` could not import the test helpers (fixed with `pythonpath`);
   - Linux fonts made one phone-width card overflow by 3 px (fixed in the card layout).

   All five CI jobs now pass on GitHub. CD (`.github/workflows/cd.yml`) has deployed to one EC2 instance,
   and its rollback was tested only in a Linux container standing in for the instance. → A runner, OS or
   server difference not yet met can still break a build or a deploy. → The Actions tab shows every run, and
   `scripts/deploy_ec2.sh` fails the run and rolls back when the new version is not healthy. → Run CD
   against a disposable instance with a deliberately broken release before trusting the rollback in
   production.
