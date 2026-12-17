# 0003: Overdrawn lots keep a count of zero and an explicit shortfall

**Status:** accepted, 2026-12-17

**Context.** `units_current` can never be negative (section 3.3), but a production fact is never
refused (R9). Two offline devices can record more use of a lot than it holds.

**Decision.** Totals only grow. `units_current` is the balance floored at zero, and
`units_shortfall` is the part below zero. The database checks
`units_current - units_shortfall = created - consumed - discarded - dispatched`. A shortfall opens
a `ReconciliationTask` that names both events. If a later sync removes the shortfall, the task
becomes `cleared`.

**Consequences.** Any sync order gives the same counts. Projection tables have no foreign keys
between each other, because an event may mention a lot that has not arrived yet; that opens an
`unknown_lot` task instead. Label codes are indexed but not unique in the database: a clash opens
a `duplicate_code` task. If one session is closed twice, only the first close is counted until a
supervisor voids or corrects one of them.
