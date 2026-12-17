# CloneLedger: Development Architecture

**Product:** End-to-end workflow, lineage tracking and analytics platform for plant tissue culture (PTC) labs and the hardening, greenhouse and nursery operations they feed.
**Audience:** Claude Code (and human engineers) building the product from an empty repository.
**Status:** v0.1, the founding architecture. Change it through Architecture Decision Records (ADRs) in `docs/adr/`, not by silent edits.

---

## 0. How to use this document

1. Read sections 1 to 3 before writing any code. They hold the product's non-negotiable rules, and most bad designs in this domain come from breaking one of them.
2. Build in the order given in section 11 (Phases). Do not start analytics, sensors or vision before the Phase 1 core loop runs end to end on simulated data.
3. When this document is silent or ambiguous, choose the simplest design that keeps the rules in section 2, record it in a short ADR, and continue.
4. Domain terms are defined in section 3.1. Use those exact names in code, the database and the UI strings.

---

## 1. What we are building and why

### 1.1 The problem

Commercial micropropagation loses money in six recurring places, which the literature has documented for decades:

| Bottleneck | Root cause | What the software must make visible |
|---|---|---|
| Labor cost (often quoted at 50 to 70% of production cost) | Every subculture is a manual transfer under a laminar flow hood | Output and clean-transfer rate per worker and session |
| Contamination | Surface microbes, handling, media and sterilization failures, and latent endophytes that appear several subcultures later (Leifert and Cassells) | Which factor (worker, hood, media batch, autoclave cycle, mother line, day) explains the excess |
| Somaclonal variation | Instability rises with subculture count, high cytokinin and callus phases (Larkin and Scowcroft, 1981) | Generation count and protocol risk for every lot, before it reaches a field |
| Physiological disorders | Hyperhydricity, browning and shoot-tip necrosis, linked to vessel atmosphere, media and growth-room conditions | Disorder rates against recipe, shelf position and climate history |
| Acclimatization losses | In-vitro plants have poor stomatal control and thin wax and depend on sugar (Hazarika, 2006; Kozai) | Hardening survival **linked back** to lab conditions per lineage |
| Production planning | Orders take 8 to 14 months, and multiplication rates vary by genotype, medium and subculture number | How many explants to initiate now to meet an order with a stated confidence |

### 1.2 The core idea

Every unit of plant material is a **node in a lineage graph** that runs from the mother stock to the dispatched tray. Each subculture creates child nodes linked to their parent, carrying who, where, which medium, which autoclave run, and which generation. Contamination tracing, survival analysis, forecasting, somaclonal risk and certification are all queries over this one graph.

### 1.3 What we deliberately do **not** build first

* **Robotics.** Robotic micropropagation in the 1980s and 1990s stalled on variable plant shape. We build the data first.
* **Climate control.** Mature greenhouse climate computers exist. We integrate with them and do not replace them.
* **Anything that needs new lab infrastructure to start.** The product must go live on paper, phones and printed QR codes (Level 0 to 1, section 8).

---

## 2. Non-negotiable product rules

These come from what made earlier lab and farm software succeed or fail. Each one has a direct consequence for the code.

| # | Rule | Engineering consequence |
|---|---|---|
| R1 | **Never add a step to the lab workflow.** Only digitize checkpoints that already exist. | Every screen maps to an existing register or checkpoint. A new form needs an ADR that names the paper record it replaces. |
| R2 | **Nothing goes inside the laminar flow hood.** | Scanning happens at the hood edge, before and after a session. The transfer UI supports "start session, then close session with counts" and never needs a per-explant tap. |
| R3 | **Offline-first.** Power cuts and patchy internet are normal. | The mobile app writes locally and syncs later. No production action may require a network round trip. |
| R4 | **Batch level is the default; vessel level is optional.** | The lineage node is a `Lot` with counts. `Vessel` is an optional child record. Every analytic must work at lot level. |
| R5 | **Paper is always a valid input.** | Backdated entries are allowed, marked `source = paper_backfill`, and kept in the audit log. Register photos can be imported (section 9.6). |
| R6 | **The lab owns its data.** | Full export (CSV and JSON) of every tenant table is a Phase 1 feature, not an afterthought. |
| R7 | **Worker metrics are about skill, not surveillance.** | Per-worker results use partial pooling (section 10.3), minimum sample sizes and confidence intervals. Raw per-worker rankings are never shown to other technicians. |
| R8 | **Hardware-agnostic.** | Sensors come in through adapters (BLE, MQTT, Modbus, CSV). No vendor-specific code outside `adapters/`. |
| R9 | **Production is never blocked by the software.** | Validation failures during sync become reconciliation tasks for a supervisor. They do not stop data capture. |
| R10 | **Append-only history.** | Production facts are events. Corrections are new events that reference the old one. Nothing is updated or deleted in place. |

---

## 3. Domain model

### 3.1 Glossary (use these names in code)

| Term | Meaning |
|---|---|
| `Organization` | A tenant (one lab company). |
| `Site` | A physical facility of an organization. |
| `Zone` | A functional area: `media_kitchen`, `sterilization`, `transfer_room`, `growth_room`, `hardening`, `greenhouse`, `net_house`, `dispatch`. |
| `Location` | A place inside a zone, hierarchical: room, then rack, then shelf, then position. A laminar flow hood is a `Location` of type `hood`. |
| `Crop` | Species, for example banana (*Musa*), date palm, potato, strawberry, sugarcane. |
| `Genotype` | A cultivar or clone, for example Grand Naine. |
| `MotherStock` | An indexed source plant or stock line from which initiations come. |
| `IndexingTest` | A virus or pathogen test (ELISA, PCR) or a genetic fidelity test (SSR or ISSR markers) on mother stock or a lot. |
| `Protocol` | The ordered stage plan for a genotype: stages, a recipe per stage, expected duration, maximum generations. |
| `Stage` | `initiation`, `establishment`, `multiplication`, `elongation`, `rooting`, `primary_hardening`, `secondary_hardening`, `nursery`, `dispatched`. The list is configurable per protocol. |
| `Recipe` / `RecipeVersion` | A medium formula (MS, WPM, B5 and variants) with components and concentrations, plant growth regulators, sucrose, gelling agent and target pH. A `RecipeVersion` is immutable once used. |
| `MediaBatch` | One preparation of a recipe version: who made it, when, volume, measured pH and EC, vessel count, and the sterilization cycle. |
| `SterilizationCycle` | One autoclave run: autoclave, start time, temperature and time profile, indicator result, evidence photo or logger file. |
| `TransferSession` | One worker at one hood over one continuous period, consuming input lots and producing output lots on given media batches. **This is the main unit of capture.** |
| `Lot` | **The lineage node.** A group of plant units with the same genotype, stage, generation, medium, creating session and location. Holds counts. |
| `LotEdge` | Parent-to-child link between lots, created by a session. The graph is a directed acyclic graph (DAG), because pooling is allowed (several parents can feed one child). |
| `Vessel` | Optional per-container record inside a lot, for labs or crops that track at vessel level. |
| `Observation` | A recorded inspection result on a lot: healthy, fungal contamination, bacterial contamination, hyperhydricity, browning, necrosis, off-type, with counts and photos. |
| `Discard` | Units removed from a lot, with a reason code. |
| `Move` | A lot changing location. |
| `SurvivalCount` | A count of surviving plants for a lot at a hardening or nursery checkpoint. |
| `Order` / `OrderLine` / `Allocation` | Customer demand by genotype, quantity and delivery week, and the lots reserved for it. |
| `Dispatch` | Lots and trays sent to a customer, with a public trace code. |
| `Certificate` | A generated compliance document (for example for NCS-TCP accreditation, phytosanitary certificates or plant passports). |
| `Worker` | A person who does lab work. May or may not have a login (section 7.2). |
| `Device` / `SensorChannel` / `Reading` | A sensor, its measured quantity, and time-series values. Device-to-location binding is time-ranged, because loggers move. |
| `Document` | A stored file: register page photo, shelf photo, indicator strip, logger export, certificate PDF. |

### 3.2 Entity relationships (core)

```
Organization ─< Site ─< Zone ─< Location (tree; includes hoods and shelves)
Crop ─< Genotype ─< MotherStock ─< IndexingTest
Genotype ─< Protocol ─< ProtocolStage >─ RecipeVersion
Recipe ─< RecipeVersion ─< MediaBatch >─ SterilizationCycle

TransferSession (worker, hood, started_at, ended_at)
   ├─ consumes ─> Lot (input, units_consumed)
   ├─ produces ─> Lot (output, units_produced, media_batch, generation)
   └─ creates  ─> LotEdge (parent_lot, child_lot, session)

Lot ─< Vessel (optional)
Lot ─< Observation, Discard, Move, SurvivalCount
OrderLine ─< Allocation >─ Lot
Dispatch ─< DispatchLine >─ Lot
Location ─< DeviceBinding >─ Device ─< SensorChannel ─< Reading
```

### 3.3 Lot rules and invariants

These rules are enforced in the domain layer and tested with property-based tests (section 12).

1. **Generation.** `child.generation = max(parent.generation) + 1` for a multiplication subculture. Initiation from mother stock starts at 0. Stage changes without cutting (for example moving to rooting medium) are configurable by protocol as "generation-preserving" or not.
2. **Count conservation.** For every lot, at every point in time:
   `units_current = units_created − units_consumed_by_sessions − units_discarded − units_dispatched`. It can never go below 0. A sync command that would make it negative becomes a reconciliation task (R9).
3. **Multiplication rate** for a session is `explants_produced / explants_consumed`, stored on the session per output genotype. It is the key input to forecasting.
4. **Immutability.** A lot's genotype, generation, creating session and media batch never change. A mistake is fixed by a `Correction` event that supersedes the original, and the projection is rebuilt.
5. **Status** is derived from events: `active`, `quarantined`, `depleted`, `discarded`, `dispatched`.
6. **Quarantine** applies to a set of lots selected by a lineage query (for example "all descendants of media batch M-0412 created in hood 3 since 3 March"). It blocks allocation and dispatch.
7. **Generation cap.** If a protocol sets `max_generation`, creating a child above the cap needs a supervisor override with a reason, and the override is logged. (The lab sets the cap per crop. For crops under certification schemes, check the scheme's current rule; do not hard-code it.)

### 3.4 Event log and projections

The system uses **append-only events plus projected state tables**, written in the same database transaction. It is not full event sourcing with a framework.

* `production_event(id uuid7, org_id, type, payload jsonb, occurred_at, recorded_at, recorded_by, device_id, source, supersedes_event_id, prev_hash, hash)`
* `source` is one of `app`, `web`, `paper_backfill`, `ocr_import`, `sensor`, `system`.
* `occurred_at` is when it happened in the lab (may be backdated); `recorded_at` is the server receive time. Both are kept; analytics use `occurred_at`.
* `hash = sha256(prev_hash || canonical_json(event))` per organization, which gives a tamper-evident audit chain for certification audits.
* Projection tables (`lot`, `lot_edge`, `lot_counts`, `transfer_session`, and so on) are updated by handlers in the same transaction. A `rebuild_projections` command must be able to regenerate them from events. This is the test that the event log is complete.

### 3.5 Lineage queries

Store edges in `lot_edge` and answer queries with recursive CTEs. Add a cached `ancestor_ids uuid[]` (or `ltree` path for the main line) on `lot` only if profiling shows a need. Required queries, each with a test and an index plan:

* All ancestors of a lot back to mother stock.
* All descendants of a lot, media batch, sterilization cycle, session, worker-day or hood-day (quarantine selection).
* The full trace for a dispatch, used for the public trace page and certificates.
* Lineage-level aggregates: contamination, multiplication and survival by mother line and by generation.

---

## 4. System architecture

### 4.1 Overview

```
 ┌──────────────── Lab site (may be offline) ────────────────┐
 │  Android phones / tablets (Expo app, SQLite, outbox)        │
 │  Bluetooth ring scanners (HID keyboard mode)                │
 │  Label printer (ZPL thermal or A4 sheets via PDF)           │
 │  BLE loggers ──> phone or gateway (MQTT) ──┐                │
 └────────────────────────┬────────────────────┼───────────────┘
                          │ HTTPS sync          │ MQTT over TLS / CSV upload
 ┌────────────────────────▼────────────────────▼───────────────┐
 │  API (FastAPI)        Ingestion (MQTT bridge, CSV adapters) │
 │  Domain layer + event log + projections                     │
 │  PostgreSQL 16 (+ TimescaleDB for readings)                 │
 │  Object storage (S3-compatible) for documents and photos    │
 │  Job queue (Postgres-backed) ──> Analytics worker (Python)  │
 └────────────────────────┬────────────────────────────────────┘
                          │
            Web app (React): dashboards, planning, QA, admin
            Public trace page (farmer scans dispatch QR)
```

### 4.2 Technology choices

Use the current stable versions at setup time and pin them in lock files.

| Layer | Choice | Why |
|---|---|---|
| Backend language | **Python 3.12+** | The analytics core (statistics, Bayesian models, forecasting, vision) lives in the Python science stack. One backend language keeps domain logic and models together. |
| API | **FastAPI**, Pydantic v2, SQLAlchemy 2.x, Alembic | Typed contracts, OpenAPI generation for the TypeScript clients. |
| Database | **PostgreSQL 16+** with **TimescaleDB** for sensor readings | Relational integrity for the lineage graph, recursive CTEs, row-level security, and time-series in the same database. Avoid a second database until scale requires it. |
| Jobs | Postgres-backed queue (for example `procrastinate`) | No Redis or broker to run in early phases. |
| Object storage | S3-compatible (MinIO locally) | Photos, register scans, certificates, logger files. |
| Web app | **React + TypeScript + Vite**, TanStack Query, a generated API client | Standard, well supported. |
| Mobile app | **React Native with Expo**, `expo-sqlite`, `expo-camera` | Android-first on low-cost phones (2 to 3 GB RAM). Native camera scanning plus HID scanner input. |
| Shared contracts | OpenAPI → generated TS client in `packages/api-client` | One source of truth for request and response shapes. |
| Analytics libraries | pandas or polars, statsmodels, scikit-learn, PyMC (Phase 3+), PyTorch (Phase 4 vision) | Proven libraries for the methods in section 10. |
| Hosting | One cloud region close to the pilot labs (for Indian labs, an India region, in line with the DPDP Act 2023) | Data residency and latency. Keep infrastructure as code from Phase 1. |
| Local development | Docker Compose: Postgres+Timescale, MinIO, Mosquitto (MQTT), API, worker, web | One command brings up the stack. |

### 4.3 Multi-tenancy

* One shared schema. Every tenant table has `org_id`.
* PostgreSQL **row-level security** on every tenant table, using `SET LOCAL app.org_id` per request. The API sets it from the authenticated session; tests assert that cross-tenant reads fail.
* Cross-lab benchmarking (Phase 4) only reads from an opt-in, anonymized aggregate schema, never from tenant tables directly.

---

## 5. Repository layout

```
cloneledger/
├── CLAUDE.md                      # working rules for Claude Code
├── docs/
│   ├── ARCHITECTURE.md            # this file
│   ├── adr/                       # 0001-*.md decision records
│   └── domain/                    # stage, recipe and register examples from pilot labs
├── apps/
│   ├── api/                       # FastAPI service
│   │   ├── cloneledger/
│   │   │   ├── domain/            # pure domain logic: lots, sessions, invariants (no I/O)
│   │   │   ├── events/            # event types, hashing, projection handlers
│   │   │   ├── db/                # SQLAlchemy models, RLS helpers, migrations (alembic/)
│   │   │   ├── api/               # routers grouped by module (section 6)
│   │   │   ├── sync/              # mobile sync endpoints and command processing
│   │   │   ├── labels/            # QR codes, ZPL and PDF label rendering
│   │   │   ├── adapters/          # sensor and import adapters (BLE gateway, MQTT, CSV, Modbus)
│   │   │   ├── reports/           # compliance and certificate generators
│   │   │   └── auth/
│   │   └── tests/
│   ├── worker/                    # analytics jobs (section 10); imports apps/api domain package
│   ├── web/                       # React app
│   └── mobile/                    # Expo app
├── packages/
│   └── api-client/                # generated TypeScript client
├── tools/
│   └── simulator/                 # synthetic lab generator (section 12.2)
├── infra/
│   ├── docker-compose.yml
│   └── terraform/                 # from Phase 1 end
└── .github/workflows/             # CI: lint, type check, tests, migrations check
```

---

## 6. Functional modules

Each module is a router group in `apps/api/cloneledger/api/`, a screen group in web and, where relevant, in mobile.

| Module | Main capabilities | Phase |
|---|---|---|
| **Setup** | Sites, zones, locations and hoods; crops, genotypes, protocols; workers and roles; label printing of location, hood and worker badge QR codes | 1 |
| **Germplasm** | Mother stock registry, indexing tests (virus and fidelity), elite clone notes, initiation records | 1 (registry), 2 (tests) |
| **Media kitchen** | Recipe versioning, media batch records with measured pH and EC, sterilization cycles with evidence, batch labels | 1 |
| **Transfer room** | Start session (scan worker badge, hood, input lot labels, media batch), close session (counts per output lot, discards), print output lot labels | 1 |
| **Growth room** | Shelf placement and moves, inspection rounds (scan shelf, record observations, optional photo), quarantine | 1 |
| **Hardening and nursery** | Transfer from rooting to hardening, survival counts at checkpoints, tray mapping | 2 |
| **Orders and dispatch** | Orders, allocations, dispatch notes, tray QR, public trace page | 2 |
| **Compliance** | Generated records and certificates from the lineage graph; audit-chain verification report | 2 |
| **Register import** | Photo of a paper register, extraction to a draft, human confirmation (section 9.6) | 2 |
| **Sensors** | Device registry, time-ranged bindings, ingestion, silence and battery alerts | 3 |
| **Analytics** | Dashboards, SPC and CUSUM alerts, contamination attribution, forecasting and planning | 1 (dashboards), 3 (models) |
| **Vision** | Image dataset management, vessel classification, shoot count | 4 |
| **Optimization** | Media experiment design (design of experiments), somaclonal risk scoring, infrastructure ROI suggestions | 4 |
| **Export** | Full tenant export (CSV and JSON), scheduled exports | 1 |

### 6.1 The Phase 1 core loop (must work end to end)

1. A supervisor creates a recipe version and a media batch, records the autoclave cycle, and prints a batch label.
2. A technician starts a transfer session on the shared phone: scans their badge, the hood QR, the input lot labels and the media batch label.
3. The technician works in the hood with no device.
4. They close the session: enter output lots (vessel and explant counts each) and discards with reasons. The app prints labels for the new lots.
5. Lots go to growth-room shelves (scan the lot, scan the shelf).
6. During the daily inspection, a technician scans the shelf, records contamination or disorder counts per lot, and can take a photo.
7. A manager sees contamination rate by worker, hood, media batch, sterilization cycle and mother line; multiplication rate by genotype, recipe and generation; and stock by stage.
8. A full export works.

All eight steps must run with the phone in airplane mode, syncing once connectivity returns.

---

## 7. Users, roles and identity

### 7.1 Roles

`owner`, `lab_manager`, `supervisor`, `technician`, `qa_officer`, `sales_dispatch`, `auditor` (read-only, scoped to a time range), and the anonymous `public_trace` view.

Permission checks live in one policy module (`auth/policy.py`) and are tested as a matrix.

### 7.2 Identity on shared lab devices

Technicians often share one phone, wear gloves and may not have email addresses.

* **Supervisors and managers:** phone-number OTP or email login.
* **Technicians:** a printed badge QR plus a short PIN on a device that a supervisor has enrolled. The device stays signed in to the organization; the badge scan sets the acting worker for each session.
* Every event stores both `device_id` and `acting_worker_id`.
* A worker can exist without a login (the supervisor records on their behalf). This keeps R1.

---

## 8. Instrumentation levels (hardware is optional)

The software must deliver value at every level. Features that need a higher level must degrade gracefully at lower ones.

| Level | Hardware | What it enables |
|---|---|---|
| 0 | Existing phones, printed QR sheets, paper registers | Batch-level lineage, register import, dashboards |
| 1 | 1 to 2 shared Android devices in wipeable cases, Bluetooth ring scanners, a label printer | Fast scanning at the hood edge, label printing |
| 2 | BLE temperature and humidity loggers on top, middle and bottom shelves; clip-on current sensors on lights and AC; an autoclave load logger | Climate history per lot, power and light failure detection, sterilization proof |
| 3 | Selected fixed cameras and an edge box | Automated vessel imaging on high-value or high-loss shelves |

### 8.1 Labels and scanning

* A QR code holds a short URL: `https://<trace-domain>/l/<code>`, where `code` is 8 characters of Crockford base32, unique per organization. The same code is printed in human-readable form for manual entry.
* Label types: lot, media batch, location or shelf, hood, worker badge, dispatch tray.
* Rendering: ZPL for common thermal printers, and PDF for A4 label sheets. Labels must survive 70% ethanol wipes. Document recommended label stock in `docs/domain/labels.md`. Lot labels are applied after autoclaving, at transfer time, or on the lid.
* Scanner input: ring scanners run in HID keyboard mode. The mobile app has a focused "scan sink" that accepts keyboard bursts ending in Enter, and also the camera scanner.

---

## 9. Mobile app and offline sync

### 9.1 Principles

* The app is a **command recorder**. It does not replicate the whole database.
* Each user action becomes a **command** (for example `StartTransferSession`, `CloseTransferSession`, `RecordObservation`, `MoveLot`) with a client-generated UUIDv7, written to a local SQLite outbox and applied optimistically to the local read model.
* The device keeps a **working set** for its site: locations, active lots, open sessions, media batches, workers and protocols. It does not keep history.

### 9.2 Sync protocol

* `POST /sync/push`: an ordered batch of commands. The server processes each one idempotently by command ID and returns `accepted`, `accepted_with_warning` or `needs_reconciliation`, with the resulting event IDs.
* `GET /sync/pull?cursor=<n>`: returns changes to the working set since a per-organization monotonic change sequence.
* Commands are processed **in device order per device**. Across devices, the server's commit order wins.

### 9.3 Conflicts

Because facts are append-only, most actions never conflict. The real conflicts are count conflicts: two devices consuming more of one lot than it holds, or a lot that was discarded on one device and used on another. The server does not auto-merge these. It accepts the fact, creates a `ReconciliationTask` for a supervisor showing both events, and flags the affected lots. This follows R9: production records are never thrown away.

### 9.4 Time

Store the device time, the server receive time and the device's clock offset at sync. Warn when the offset is over 5 minutes. Analytics use `occurred_at`.

### 9.5 Localization and accessibility

* i18n from the first screen (i18next). Start with English, Hindi and Tamil. All strings live in resource files.
* Large touch targets for gloved hands, high contrast, and number pads for counts.
* Voice entry for counts is a Phase 2+ option.

### 9.6 Register import (paper to data)

1. A user photographs a register page and picks the register type (media, transfer, growth room, dispatch).
2. A vision-capable language model extracts rows into a structured draft using a per-register-type schema. Keep the model provider behind an interface (`extraction/provider.py`) and its name in configuration.
3. The draft always goes to a human confirmation screen, side by side with the photo. Nothing becomes an event without confirmation. Confirmed rows become events with `source = ocr_import` and a link to the source document.
4. Before relying on it, measure field-level accuracy on real handwritten samples from pilot labs, including Hindi and Tamil. Store the evaluation set in `tools/eval/register_import/`.
5. The same flow loads 2 to 3 years of historic registers to seed the forecasting priors.

---

## 10. Analytics and AI

### 10.1 Principles

1. **Descriptive before predictive.** Dashboards that count correctly come first. A model that sits on miscounted data is worse than no model.
2. **Every model must prove itself on simulated data first** (section 12.2): inject a known effect, such as hood 3 having twice the contamination, and show that the model recovers it with honest uncertainty.
3. **Show uncertainty.** Every estimate carries an interval and the sample size behind it. Below a minimum sample, show "insufficient data", not a number.
4. **Explain, then recommend.** Outputs read like "media batch M-0412 with hood 3 explains most of this week's excess contamination", with the evidence one click away.
5. Models run as jobs in `apps/worker`, write results to `analytics_*` tables with model version and input data window, and never write to production tables.

### 10.2 Descriptive metrics (Phase 1)

* Contamination rate = contaminated units / inspected units, by worker, hood, media batch, sterilization cycle, mother line, genotype, generation and week.
* **Detection delay**, the days from session to first contamination observation. Early contamination (a few days) points to handling, hood or media. Contamination that appears late, or keeps recurring down one lineage across generations, points to latent endophytes in the mother line. This delay is shown on the lineage view and used as a feature in 10.3.
* Multiplication rate by genotype × recipe version × generation.
* Disorder rates (hyperhydricity, browning, necrosis) by recipe, shelf position and (Phase 3) climate history.
* Hardening survival by lineage, lab stage durations and recipe.
* Worker throughput: explants per hour of session time (shown to supervisors only; R7).

### 10.3 Contamination surveillance and attribution (Phase 3)

* **Surveillance:** Statistical process control, with p-charts per factor and **CUSUM** on daily contamination rates per hood and per media batch. This is the method hospital infection control uses for outbreak detection. Alerts go to supervisors with the lots involved.
* **Attribution:** A binomial generalized linear mixed model (GLMM) with crossed random effects for worker, hood, media batch, sterilization cycle, mother line and week, plus fixed effects for genotype, stage and detection delay. Start with frequentist fitting (statsmodels or similar) and move to a Bayesian hierarchical model (PyMC) once data volume allows it.
  * **Partial pooling** shrinks estimates for factors with few observations. This matters for fairness to workers (R7) and for not over-reacting to one bad day.
  * **Confounding check:** If two factors are nearly aliased (for example a worker who always uses hood 3), report that they cannot be separated and suggest a rotation, instead of blaming one of them.
* **Action:** From an attribution result, the system proposes a quarantine set using the lineage query (3.5). A supervisor confirms it.

### 10.4 Production forecasting and planning (Phase 3)

* A **stage-structured cohort model**, similar in structure to the matrix population models used in demography and ecology. Each protocol stage has a duration distribution, a loss probability and, for multiplication, a multiplication-rate distribution that depends on genotype, recipe and generation, and that falls with generation where the data shows it.
* Run it as a **Monte Carlo simulation** of current stock forward to give the distribution of plants ready by week.
* **Backward planning:** for an order of N hardened plants in week W at confidence p, compute how many explants to initiate or subculture each week. Respect the generation cap: when lines approach the cap, the plan schedules new initiations from mother stock.
* **Cold start:** the lab manager enters prior ranges ("multiplication 3 to 4 times per 4 weeks, 10% loss"). These are updated with observed data (Bayesian updating, or simple weighted pooling at first) as sessions accumulate. Imported historic registers (9.6) speed this up.
* Validate by back-testing on the simulator and, later, on each lab's own history.

### 10.5 Somaclonal risk score (Phase 4)

Start as a transparent **rule-based score**, not a black-box prediction: generation relative to cap, cytokinin concentration in the recipe versions used along the lineage, whether a callus phase occurred, and known genotype susceptibility. Once fidelity tests (SSR or ISSR) and field off-type reports are linked to lineages, calibrate the weights against them. Label the score as a risk indicator, never as a genetic result.

### 10.6 Vessel vision (Phase 4)

* Collect the dataset from Phase 1 onward: inspection photos are linked to lots and to the technician's observation, which gives weak labels at no extra cost.
* Classes: healthy, fungal, bacterial (turbid medium), hyperhydric, browning, plus a shoot-count estimate.
* Start with transfer learning on a small convolutional network suited to on-device use. Train only when there are several thousand labeled images per major class, and evaluate per lab and per crop because lighting and vessels differ.
* Vision suggests; the technician confirms. Its precision and recall are shown on a QA screen.

### 10.7 Media optimization (Phase 4)

Support designed experiments (factorial, response surface and mixture designs, following work such as Niedz and Evens on mineral nutrition) with planned treatments linked to lots, then fit response models, including machine learning where data allows (see Hesami and Jones, 2020, for a review of AI methods in plant tissue culture). The software designs the experiment; it does not change production recipes on its own.

### 10.8 Infrastructure return on investment (Phase 4)

Turn attribution and climate results into costed suggestions, for example "hood 3 runs 2.4 times the contamination of the others over 6 weeks; expected monthly saving from replacing its HEPA filter is X". This makes the lab's own data justify any infrastructure spend.

---

## 11. Build phases and exit criteria

Each phase ends with a demo on the simulator and, from Phase 1 on, a pilot lab.

### Phase 0: Foundations (about 2 weeks)
* Monorepo, CI (lint, type check, tests, migration check), Docker Compose stack.
* Auth, organizations, RLS with cross-tenant tests.
* Event log with hash chain, projection framework and `rebuild_projections`.
* Simulator skeleton generating a small lab (section 12.2).
* **Exit:** `make up` runs the stack; a projection rebuild from events reproduces identical tables; a cross-tenant read test fails as expected.

### Phase 1: Core loop MVP (about 8 to 10 weeks)
* Setup, germplasm registry, media kitchen, transfer room, growth room, labels, export.
* Mobile app with offline outbox and sync; web dashboards from 10.2.
* **Exit:** the eight steps in 6.1 run with the phone offline; one pilot lab runs one crop in one growth room for a full multiplication cycle, with paper only as backup; the count invariants hold on all pilot data.

### Phase 2: Downstream and compliance
* Hardening and nursery, orders and dispatch, public trace page, compliance documents, register import, indexing tests.
* **Exit:** a dispatched tray's QR shows its lineage and certification; a compliance pack for one batch is generated without manual editing.

### Phase 3: Sensors and models
* Sensor adapters, device health alerts, climate history per lot.
* SPC and CUSUM alerts, contamination attribution, forecasting and backward planning.
* **Exit:** on the simulator, attribution recovers injected effects within its intervals; forecasting back-tests within agreed error on pilot history.

### Phase 4: Vision and optimization
* Vessel vision, media experiment design, somaclonal score, infrastructure suggestions, opt-in benchmarking.

---

## 12. Quality and testing

### 12.1 Tests

* **Domain:** unit tests plus property-based tests (Hypothesis) for count conservation, generation rules, DAG acyclicity and quarantine selection.
* **Events:** every event type round-trips; projection rebuild equals live projection.
* **Sync:** replay tests with shuffled cross-device ordering, duplicate pushes (idempotency) and conflicting consumption (reconciliation task created, nothing lost).
* **API:** contract tests against the OpenAPI schema; the permission matrix; RLS isolation.
* **Mobile:** offline scenario tests for the core loop.
* **Analytics:** parameter-recovery tests on simulated data (12.2) for every model.

### 12.2 The lab simulator (`tools/simulator`)

This is a core asset, not test scaffolding. It generates realistic event streams for a configurable lab: workers with skill levels, hoods with contamination propensity, media batches with occasional failures, mother lines with latent endophytes that appear after k generations, multiplication rates that fall with generation, growth-room shelf temperature gradients, hardening survival tied to lab history, power cuts and offline devices.

It serves three purposes: development data before a pilot exists, ground truth for validating models, and demo data for sales.

### 12.3 Non-functional requirements

| Area | Requirement |
|---|---|
| Offline | The core loop works with no network for at least 7 days on one device. |
| Performance | Scan-to-feedback under 300 ms on a low-end Android phone. Lineage query for a dispatch under 1 s at 10 million lots. |
| Audit | Hash chain verified nightly; verification report available to auditors. |
| Security | TLS everywhere; encryption at rest; least-privilege roles; secrets in a secret manager, never in the repository. |
| Privacy | Worker personal data minimized; per-worker analytics visible only to supervisor roles and above. |
| Backups | Daily database backups with point-in-time recovery; a restore test every quarter. |
| Longevity | Open formats for exports; no vendor-locked sensors; schema migrations always forward-compatible for one release. |

---

## 13. Decisions to confirm with the product owner

These defaults are used until the owner says otherwise. Each becomes an ADR.

| Decision | Default |
|---|---|
| Pilot crop | Banana (high volume, certification-driven, well-documented contamination and off-type problems) |
| Pilot lab profile | Mid-size lab: about 4 hoods, 2 growth rooms, 1 hardening area |
| Languages at launch | English, Hindi, Tamil |
| Hosting region | A cloud region in India |
| Tracking granularity at launch | Lot level; vessel level only for crops the pilot asks for |
| Label printer | One common thermal (ZPL) model plus A4 PDF sheets |
| Register-import model provider | Behind an interface; chosen after the accuracy evaluation in 9.6 |

---

## 14. First tasks for Claude Code

1. Create the repository layout in section 5, `CLAUDE.md`, and ADR 0001 ("Record architecture decisions").
2. Docker Compose with Postgres plus TimescaleDB, MinIO and Mosquitto. Add a FastAPI health endpoint and CI.
3. Build `production_event` with the hash chain, the projection handler registry and `rebuild_projections`, with tests.
4. Add organizations, users, workers and RLS, with cross-tenant tests.
5. Implement the domain layer for `Lot`, `LotEdge`, `TransferSession`, `MediaBatch`, `SterilizationCycle`, `Observation`, `Discard` and `Move`, with property-based invariant tests, before any API routes.
6. Write the simulator's first version, enough to generate a month of a small lab's sessions and observations.
7. Then build the Phase 1 API routes, the sync endpoints, the mobile app and the dashboards, in the order of the core loop in 6.1.

---

## 15. Key references

* Murashige, T. and Skoog, F. (1962). A revised medium for rapid growth and bio assays with tobacco tissue cultures. *Physiologia Plantarum* 15: 473–497.
* Larkin, P. J. and Scowcroft, W. R. (1981). Somaclonal variation: a novel source of variability from cell cultures for plant improvement. *Theoretical and Applied Genetics* 60: 197–214.
* Leifert, C. and Cassells, A. C. (2001). Microbial hazards in plant tissue and cell cultures. *In Vitro Cellular and Developmental Biology – Plant* 37: 133–138.
* Etienne, H. and Berthouly, M. (2002). Temporary immersion systems in plant micropropagation. *Plant Cell, Tissue and Organ Culture* 69: 215–231.
* Hazarika, B. N. (2006). Morpho-physiological disorders in in vitro culture of plants. *Scientia Horticulturae* 108: 105–120.
* Kozai, T. and colleagues: work on photoautotrophic (sugar-free) micropropagation.
* Niedz, R. P. and Evens, T. J.: mixture and response-surface designs for plant tissue culture media.
* Hesami, M. and Jones, A. M. P. (2020). Application of artificial intelligence models and optimization algorithms in plant cell and tissue culture. *Applied Microbiology and Biotechnology* 104: 9449–9485.
* Department of Biotechnology, Government of India: National Certification System for Tissue Culture Raised Plants (NCS-TCP) standards and guidelines. Use the current published version for any compliance logic.
