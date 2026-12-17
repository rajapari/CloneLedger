# 0009: Mother stock and transfer room

**Status:** accepted, 2026-12-17

**Context.** Transfer sessions are the main unit of capture. Rule 7 of section 3.3 wants a
supervisor override above the generation cap, while R9 says production is never blocked. Lots do
not name a protocol, so it is also open which cap applies.

**Decision.**

| Form | Replaces |
|---|---|
| Mother stock | the mother plant register |
| Lot registration | a line in the initiation register, or the stock count at go-live |
| Session start and close | a line in the transfer register, opened and closed |

- The technician enters counts only. Genotype, parents, generation, worker, hood and start time
  follow from the start and from the input lots.
- A close that cannot be turned into lineage (a parent that is not an input, mixed genotypes
  without a choice) is refused with a code that names the line, because the form is still open and
  can be fixed. Everything else is recorded, and the answer lists what a supervisor has to review.
- Above the cap, a supervisor can give a reason at close. Without one the lot is still recorded and
  a `generation_cap_exceeded` task opens. Resolving it with a note is the override afterwards.
- With several active protocols for a genotype, the lowest cap counts. A stage keeps the generation
  only if all of them agree.
- The cap is stored in the event. Protocols can be switched off later, and a rebuild must not
  depend on them.
- Sessions cannot be filtered by worker, because per-worker figures are for supervisors only (R7).
- Supervisors manage mother stock.

**Consequences.** After migration 0003, run `make rebuild-projections` to fill the new columns of
existing sessions. If labs need different caps for the same genotype at once, lots will have to
name their protocol.
