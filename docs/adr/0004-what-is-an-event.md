# 0004: Production facts are events; accounts and setup data are rows

**Status:** accepted, 2026-12-17

**Context.** The architecture makes production facts append-only, and lists workers, sites and
crops as tables without saying whether they are events too.

**Decision.** What happened to plants or media is an event. Organizations, users, workers and
(in Phase 1) sites, locations, crops and protocols are ordinary rows that can be edited.
Two event types are not named in the architecture: `lot_registered`, for initiations and for the
stock a lab already has when it starts, and `reconciliation_resolved`. Events carry the genotype
and generation that the device saw, so each one can be understood alone.

Payload numbers that are not integers are decimals stored as strings, so that the hash of an
event never depends on float formatting.

**Consequences.** A rebuild covers production data only. Setup data needs its own change log if an
auditor asks for one.
