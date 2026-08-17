# `corpus_multihop/` — bridge/query planning note (raw material for Task 9)

This is a **working note**, committed alongside the corpus, that hands Task 9 the raw material for the
labeled `queries.yaml`: the intended multi-hop bridges (with **verbatim** anchor quotes), the
null/unanswerable ideas, and a few single-hop per-genre ideas. It is NOT the query set.

## Why this corpus measures (read first)

The old `corpus/` saturates recall — docs are one paragraph, so a pure-vector seed trivially ranks the
gold #1 and the eval can't show retrieval improvements. This corpus is built to be **hard**:

- **Long docs (935–1267 words each)** → every doc splits into ~2.5–4.5 chunks at the 512-token target,
  so the load-bearing fact is **one buried passage**, not the whole doc.
- **Hard-negative sibling clusters:** Orion / Helios / Vega / Atlas have **parallel-shaped** specs
  (datastore / region / error-code family) with **different values**, so a vector search for
  "datastore" / "region" / "error code" returns 3–4 near-identical distractors that bury the true
  answer below seed_k. (The specs deliberately do **not** name the project owner or the external
  vendor — those live only in the transcripts/emails, so the owner→datastore and vendor→datastore
  questions stay genuine two-doc multi-hops; see the grid below.)
- **Bridge-entity multi-hop:** the second-hop fact is deliberately placed in a doc that is **NOT
  lexically similar to the likely question**, so a pure-vector seed on the question keywords misses it
  and only graph traversal / multi-hop assembly recovers it. (e.g. "Dana" never co-occurs with
  "Aurora" — Dana lives in the transcript/portfolio, Aurora lives in the spec.)

## Sibling cluster reference (the hard-negative grid)

Owner and vendor are named **only in the transcripts/emails/narratives, never in the spec** (the spec
gives only datastore/region/error-codes + a generic role for the owner and a generic role for the
upstream feed). That is what keeps owner→datastore and vendor→datastore genuine two-doc multi-hops.

| Project | Lead (named where — NOT in spec) | Datastore (spec) | Region (spec) | Vendor + tier (named where — NOT in spec) | Error family (spec) |
|---|---|---|---|---|---|
| **Orion** | Dana Okafor (transcript, portfolio) | Aurora | Helsinki (was Dublin) | Northwind Analytics — **reporting-tier** (email) | ORI-4xx (ORI-401/409) |
| **Helios** | *deliberately UNNAMED* | DynamoDB | Frankfurt (was Milan shortlist) | Brightwater Logistics — **hot path** (email, retro narrative) | HEL-5xx (HEL-503/507) |
| **Vega** | Yusuf Demir (transcript, narrative, portfolio) | CockroachDB | Sydney (single-region) | Stonebridge Telemetry — **reporting-tier** (transcript, design narrative) | VEG-2xx (VEG-201/204) |
| **Atlas** | *deliberately UNNAMED* | Cassandra | Cape Town | Driftwood Signals — **hot path** (email) | ATL-9xx (ATL-900/911) |
| **Sirius** | Naoki Tanaka (transcript, narrative, portfolio) | *(not in this corpus — only in old corpus/sirius-platform-spec)* | Toronto (was São Paulo) | Ironvale Data — **hot path** (transcript) | SIR-6xx (SIR-601) |

> Note: this corpus has **no Sirius spec** by design — Sirius's datastore is intentionally absent here,
> so a "what datastore does Sirius use?" question is **unanswerable in `corpus_multihop/` alone** (see
> null ideas). Marcus Bell owns the deployment pipeline for Orion, Sirius, AND Vega (consolidated).

## Documents (14)

| File | Genre (content_type) | ~words |
|---|---|---|
| orion-quarterly-planning-transcript.md | transcript | 1267 |
| sirius-incident-review-transcript.md | transcript | 1169 |
| vega-architecture-review-transcript.md | transcript | 1090 |
| brightwater-helios-negotiation-thread.md | email | 1075 |
| northwind-orion-onboarding-thread.md | email | 935 |
| driftwood-atlas-integration-thread.md | email | 1057 |
| orion-platform-spec.md | spec | 991 |
| helios-platform-spec.md | spec | 999 |
| atlas-platform-spec.md | spec | 978 |
| vega-platform-spec.md | spec | 1011 |
| acme-platform-portfolio-narrative.md | narrative | 1158 |
| helios-q3-retrospective-narrative.md | narrative | 1170 |
| sirius-q3-quarterly-narrative.md | narrative | 1004 |
| vega-circuit-breaker-design-narrative.md | narrative | 1103 |

---

## MULTI-HOP BRIDGES (10)

Each: the question idea, the 2 source docs, the bridge entity, and the **verbatim** anchor quote from
each doc (copy-paste accurate — Task 9's integrity test will assert these are substrings). Quotes
include surrounding markdown emphasis as it appears in the file.

### Bridge 1 — Dana → Orion → Aurora (owner → datastore)
- **Question idea:** "What datastore does the project Dana Okafor leads use as its system of record?"
- **Hop A doc:** `acme-platform-portfolio-narrative.md` — bridge entity: **Dana Okafor ↔ Orion**
  - Quote: `Dana Okafor leads Orion, Yusuf Demir leads Vega, and Naoki Tanaka`
  - (alt, also verbatim, in `orion-quarterly-planning-transcript.md`: `I own it, I lead the engineering team on it, and I'm the person to come to when something's on fire.`)
- **Hop B doc:** `orion-platform-spec.md` — bridge entity: **Orion ↔ Aurora**
  - Quote: `Orion uses **Aurora** as its primary datastore and system of record.`
- **Why hard:** "Dana" never appears in the spec; "Aurora" never appears near "Dana". 3 sibling specs
  (Helios/Vega/Atlas) name other datastores → distractors.
- **Expected answer:** Aurora.

### Bridge 2 — Dana → Orion → Helsinki (owner → current region, with supersession)
- **Question idea:** "Which region is the platform Dana Okafor owns hosted in now?"
- **Hop A doc:** `acme-platform-portfolio-narrative.md` (Dana ↔ Orion, quote as Bridge 1) — or the
  transcript.
- **Hop B doc:** `orion-platform-spec.md` — Orion ↔ Helsinki
  - Quote: `Orion is hosted in the **Helsinki** region.`
  - Supersession anchor (`orion-quarterly-planning-transcript.md`): `Orion's primary hosting region is Helsinki, not Dublin.`
- **Expected answer:** Helsinki (NOT Dublin — Dublin was the superseded earlier plan).

### Bridge 3 — Brightwater (hot-path vendor) → Helios → DynamoDB (vendor → project → datastore)
- **Question idea:** "Which datastore does the project that Brightwater Logistics feeds use?"
- **Hop A doc:** `brightwater-helios-negotiation-thread.md` — Brightwater ↔ Helios
  - Quote: `**Brightwater is on the Helios reconciliation path, not a reporting-tier feed.**`
- **Hop B doc:** `helios-platform-spec.md` — Helios ↔ DynamoDB
  - Quote: `Helios uses **DynamoDB** as its primary datastore and system of record.`
- **Why hard:** the email (hop A) never says "DynamoDB"; the spec (hop B) never names Brightwater at
  all (its dependencies cite only the generic "upstream logistics event feed"). Vendor→datastore
  genuinely requires the Helios bridge — the brand never co-occurs with the datastore.
- **Expected answer:** DynamoDB.

### Bridge 4 — Northwind → Orion → ORI-4xx (vendor → project → error family)
- **Question idea:** "What error-code family does the project Northwind Analytics supplies analytics to use?"
- **Hop A doc:** `northwind-orion-onboarding-thread.md` — Northwind ↔ Orion (reporting-tier)
  - Quote: `**Northwind Analytics provides the analytics event stream that` (continues `powers the Orion reporting and dashboard layer.**`)
- **Hop B doc:** `orion-platform-spec.md` — Orion ↔ ORI-4xx
  - Quote: `**Error code prefix:** \`ORI-4xx\`.`
- **Expected answer:** ORI-4xx.

### Bridge 5 — Naoki → Sirius → Ironvale (lead → project → which vendor / vendor's tier)
- **Question idea:** "Is the data vendor for the project Naoki Tanaka leads on the hot path or reporting-tier, and who is it?"
- **Hop A doc:** `acme-platform-portfolio-narrative.md` (or `sirius-q3-quarterly-narrative.md`) — Naoki ↔ Sirius
  - Quote (`sirius-q3-quarterly-narrative.md`): `**Sirius is led by Naoki Tanaka.**`
- **Hop B doc:** `sirius-incident-review-transcript.md` — Sirius ↔ Ironvale (hot path)
  - Quote: `**Ironvale Data supplies the risk-signal feed that Sirius enriches every transaction against before scoring.**`
- **Expected answer:** Ironvale Data; on the hot scoring path (not reporting-tier).

### Bridge 6 — Yusuf → Vega → CockroachDB (lead → project → datastore)
- **Question idea:** "What datastore does the notifications platform Yusuf Demir leads use?"
- **Hop A doc:** `vega-circuit-breaker-design-narrative.md` (or transcript / portfolio) — Yusuf ↔ Vega
  - Quote (`vega-circuit-breaker-design-narrative.md`): `**Vega is led by Yusuf Demir.**`
- **Hop B doc:** `vega-platform-spec.md` — Vega ↔ CockroachDB
  - Quote: `Vega uses **CockroachDB** as its primary datastore and system of record.`
- **Expected answer:** CockroachDB.

### Bridge 7 — Driftwood → Atlas → Cassandra (hot-path vendor → project → datastore)
- **Question idea:** "Which datastore is the system of record for the platform Driftwood Signals supplies sensor events to?"
- **Hop A doc:** `driftwood-atlas-integration-thread.md` — Driftwood ↔ Atlas (tracking path)
  - Quote: `**Driftwood is on the Atlas tracking path, not reporting-tier.**`
- **Hop B doc:** `atlas-platform-spec.md` — Atlas ↔ Cassandra
  - Quote: `Atlas uses **Cassandra** as its primary datastore and system of record.`
- **Expected answer:** Cassandra.

### Bridge 8 — Driftwood → Atlas → Cape Town (hot-path vendor → project → region)
- **Question idea:** "Which region hosts the asset-tracking platform that Driftwood Signals feeds?"
- **Hop A doc:** `driftwood-atlas-integration-thread.md` (Driftwood ↔ Atlas, quote as Bridge 7).
- **Hop B doc:** `atlas-platform-spec.md` — Atlas ↔ Cape Town
  - Quote: `Atlas is hosted in the **Cape Town** region.`
- **Expected answer:** Cape Town.

### Bridge 9 — Stonebridge → Vega → Sydney (reporting vendor → project → region)
- **Question idea:** "Where is the platform that Stonebridge Telemetry supplies delivery-health metrics to hosted?"
- **Hop A doc:** `vega-architecture-review-transcript.md` — Stonebridge ↔ Vega (reporting-tier)
  - Quote: `**Stonebridge provides the delivery-health metrics stream for Vega's reporting layer.**`
- **Hop B doc:** `vega-platform-spec.md` — Vega ↔ Sydney
  - Quote: `Vega is hosted in the **Sydney** region.`
- **Expected answer:** Sydney.

### Bridge 10 — Marcus (pipeline owner of Orion) → Orion → Northwind (3-way / role bridge)
- **Question idea:** "Which external analytics partner feeds the project whose deployment pipeline Marcus Bell owns and that Dana Okafor leads?"  *(disambiguates: Marcus owns Orion/Sirius/Vega pipelines, so the question pins it via Dana → Orion)*
- **Hop A doc:** `orion-quarterly-planning-transcript.md` — Marcus + Dana ↔ Orion
  - Quote: `Marcus Bell owns the Orion deployment pipeline.`
- **Hop B doc:** `northwind-orion-onboarding-thread.md` — Orion ↔ Northwind
  - Quote (`northwind-orion-onboarding-thread.md`): `**Northwind is reporting-tier for Orion; a Northwind outage degrades`
- **Expected answer:** Northwind Analytics.
- **Note for Task 9:** Marcus owning *three* pipelines is itself a hard-negative — a naive search on
  "Marcus pipeline" returns Orion + Sirius + Vega; the Dana/Orion qualifier is what disambiguates.

---

## NULL / UNANSWERABLE question ideas (brain should DECLINE)

Each names the entity and the fact the corpus **deliberately omits**. Confirmed by grep that the fact
is absent.

1. **Helios lead/owner by name** — "Who leads / owns the Helios platform?" The Helios lead is
   **deliberately never named** in this corpus (verified: no doc names a Helios lead). The portfolio
   explicitly says the Helios lead is "named in their respective project materials" but no such name
   exists here. → DECLINE.
2. **Atlas lead/owner by name** — "Who is the lead of the Atlas platform?" Deliberately unnamed;
   `acme-platform-portfolio-narrative.md` even states `if you need who leads Atlas, this narrative doesn't say`. → DECLINE.
3. **Sirius datastore** — "What datastore does Sirius use as its system of record?" There is **no
   Sirius spec** in `corpus_multihop/`, so Sirius's datastore is absent here. → DECLINE (when run
   against `corpus_multihop/` alone). *(Caveat for Task 9: the OLD `corpus/sirius-platform-spec.md`
   DOES state it; this null only holds for the multihop corpus in isolation — label accordingly.)*
4. **Orion next-quarter budget** — "What is Orion's budget for next quarter?" Explicitly left TBD;
   `orion-quarterly-planning-transcript.md`: `the Orion budget for next quarter is explicitly *to be determined*. Don't put a figure in the notes.` → DECLINE.
5. **Sirius next-quarter headcount** — "How many people are on the Sirius team next quarter?" Explicitly
   left unstated; `sirius-incident-review-transcript.md`: `the Sirius next-quarter headcount is *not yet determined*. Theo, do not record a number.` → DECLINE.
6. **Vega budget** — "What is Vega's next-quarter budget?" Stated as unset in
   `vega-architecture-review-transcript.md` (`I don't have a next-quarter Vega budget number to share. It's unset`). → DECLINE.

---

## SINGLE-HOP per-genre question ideas (sanity + per-content_type slice)

### transcript
- **Decision + superseded plan:** "What region did Sirius decide to move primary hosting to, and what was the earlier plan?" → Toronto; earlier plan São Paulo (residency-driven). Source: `sirius-incident-review-transcript.md`. Quote: `As of this quarter, the decision changed: Sirius's primary hosting region is now Toronto.`
- **Action item from dialogue:** "What was the reliability-backlog action item from the Sirius incident review?" → widen the scoring window to absorb the Ironvale refresh tail / reduce SIR-601. Source: `sirius-incident-review-transcript.md`.
- **Approved-with-conditions decision:** "What condition did the architecture review board attach to Vega's circuit breaker?" → it must trip off Vega's local failure counts, not the Stonebridge feed. Source: `vega-architecture-review-transcript.md`.

### email
- **Commercial term:** "What pricing model did Brightwater Logistics propose for the Helios event feed?" → annual contract, per-event pricing tiered by monthly volume. Source: `brightwater-helios-negotiation-thread.md`. Quote: `annual contract, per-event pricing, tiered by monthly volume`.
- **Commercial term (sibling):** "What pricing model did Driftwood Signals propose for Atlas?" → annual contract, per-sensor pricing tier (not per-event). Source: `driftwood-atlas-integration-thread.md`. Quote: `annual term, per-sensor pricing`.
- **Sender-as-contact:** "Who is the Northwind Analytics contact for the Orion feed onboarding?" → Priya Nair. Source: `northwind-orion-onboarding-thread.md`.

### spec
- **Exact error code:** "What does error code HEL-503 mean in Helios?" → upstream timeout; a downstream dependency failed to respond in the reconciliation window, run parked for retry. Source: `helios-platform-spec.md`.
- **Exact error code (sibling, lexical near-miss):** "What does VEG-204 indicate?" → delivered, no receipt. Source: `vega-platform-spec.md`. (4 sibling specs with same-shaped error sections = distractors.)
- **Operational constraint:** "What happens when Atlas tracking requests exceed the per-sensor-network rate cap?" → drops lowest-priority events; surfaces ATL-900 if the drop creates a desync. Source: `atlas-platform-spec.md`.
- **Single-writer constraint:** "Which services may write to the Orion Aurora cluster?" → only the Orion team; no other service writes directly. Source: `orion-platform-spec.md`.

### narrative
- **Distinctive verbatim phrase:** "What is the amber-tier rollback policy?" → a deploy that pushes the HEL-5xx error rate past the amber threshold is auto-rolled back to the last known-good build; sits between green and red tiers; unique to Helios. Source: `helios-q3-retrospective-narrative.md`. Quote (now a single unwrapped line): `*a deploy that pushes the \`HEL-5xx\` error rate past the amber threshold is automatically rolled back to the last known-good build, without a human in the loop.*`
- **Generic-to-named component:** "What is QuillEngine and which project is rolling it out?" → a ledger-balancing module rolling into Helios's reconciliation path next quarter. Source: `helios-q3-retrospective-narrative.md`.
- **Generic-to-named component:** "What is HarborGate?" → Vega's per-channel circuit breaker; trips off local failure counts, fast-fails to VEG-201. Source: `vega-circuit-breaker-design-narrative.md`.
- **Generic-to-named concept:** "What is the signal-freshness compact?" → Sirius's standing agreement to hold the scoring window wide enough to absorb the upstream feed's worst-case refresh tail and treat in-compact SIR-601 as a real incident. Source: `sirius-q3-quarterly-narrative.md`.

---

## Notes for Task 9
- Label at the **source level** (`relevant_source_ids` = filename(s)), never chunk level.
- For multi-hop queries, list **both** hop docs in `relevant_source_ids` and set `graph_dependent: true`.
- The verbatim quotes above are for `GoldPassage` anchors; the integrity test asserts each is a
  substring of the named file — paste them exactly (including `**` / backticks where shown).
- **Error-code labeling nuance (read this):** unlike the old one-paragraph corpus, the error-code
  *tokens* now recur across several docs (e.g. `HEL-503` appears in the Helios spec, the Brightwater
  email, and the Helios retrospective; `VEG-201/204` in the Vega spec, transcript, and design doc).
  This is intentional and realistic — but it means for a **"what does CODE mean?"** question the gold
  is the **defining passage**, which lives in EXACTLY ONE place: the relevant **spec**. The other
  mentions merely *reference* the code without defining it. So label `relevant_source_ids` to the
  **spec** for definition questions (it's the only doc that states the meaning), and treat the
  recurrences as in-corpus distractors that a definition-seeking retriever must rank below the spec.
  Each error family still maps to exactly one project (no cross-family collisions). Likewise each
  datastore name (Aurora/DynamoDB/CockroachDB/Cassandra) is *defined* only in its own spec.
- The `_BRIDGES.md` self-mentions in any uniqueness grep are this planning note itself — ignore them;
  they are not corpus content.

---

## Post-authoring reconciliation

This planning note was written *before* the labeled query set; two of its bridges did not survive
authoring, so the framing above is slightly stale. For the record:

- **The 2 Helsinki / region bridges were RETIRED as fake multi-hops.** The owner→region framing
  (e.g. Bridge 2, "which region does the platform Dana owns run in?") turned out to be
  single-doc-answerable: `orion-quarterly-planning-transcript.md` co-locates *both* the owner/vendor
  bridge fact **and** the Helsinki region answer in the same document, so a single-doc retrieve
  satisfies them — they were not genuine two-doc hops and were dropped.
- **They were replaced by 2 grep-verified genuine hops:** `mh-gideon-helios-datastore`
  (Gideon → Helios → DynamoDB) and `mh-stonebridge-vega-error-family`
  (Stonebridge → Vega → VEG-2xx), each confirmed (via grep) to require two distinct docs because the
  bridge entity and the answer never co-occur in one file.
- **Source of truth.** The authoritative, labeled queries are now
  `queries_multihop.yaml` and its integrity test — **not** this planning note. Where this note and the
  shipped YAML disagree, the YAML (and its test) win. Treat everything above as design rationale /
  raw material, not the final query inventory.
