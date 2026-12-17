# 0002: Corrections replace an event in place and replay history

**Status:** accepted, 2026-12-17

**Context.** Events are append-only, and a mistake is fixed by a superseding event (sections 2
and 3.3). The architecture does not say where in the history the correction takes effect.

**Decision.** A correction is an event with `supersedes_event_id`. It has the type of the
original, or is `event_voided` to withdraw it. Projections are built from the effective history,
in which the correction stands at the position of the original. Appending a correction rebuilds
the projections of that organization in the same transaction. An event can be superseded once;
the next correction targets the previous one.

**Consequences.** Later events on the same lot stay valid after a correction. A correction costs
a full replay for the organization, during which its other writes wait. A simulated month of 860
events replays in seconds. Before a lab has years of history, limit the replay to the affected
lots.
