# 0008: Setup and media kitchen

**Status:** accepted, 2026-12-17

**Context.** Phase 1 adds the first forms. Rule R1 asks which paper record each one replaces. The
architecture also leaves open how batches and autoclave runs are linked, and what can be edited.

**Decision.**

| Form | Replaces |
|---|---|
| Media batch | a line in the media preparation register |
| Sterilization cycle | a line in the autoclave log |
| Recipe version | the recipe sheet on the media kitchen wall |
| Sites, locations, crops, protocols, workers | one-time setup by a manager, not a daily step |

- A batch is mixed before it is autoclaved, and one run holds several batches. The cycle event
  therefore lists its batches. A batch can be run again; the latest run counts. This replaces
  `sterilization_cycle_id` on the batch event, before any lab has recorded one.
- Recipe versions and protocol stages cannot change once created. The database refuses it. A
  change is a new version or a new protocol.
- Other setup data can be renamed or switched off, but not deleted, because events refer to it.
- Problems with a batch (not sterilized, failed indicator, pH off target by more than 0.2, unknown
  recipe) are returned as warning codes. They never block recording (R9).
- The client creates the event ID and the item ID, so sending a request twice is safe.
- Supervisors manage recipes, as in the core loop. Setup stays with managers and owners. Only an
  owner can create or change an owner, and nobody can change their own role or switch themselves
  off.
- Labels carry names, dates and codes but no words, so they need no translation.

**Consequences.** Migration 0002 fails on a database that already holds media batches; recreate a
development database. The built-in printer fonts have no Devanagari or Tamil, so a name in those
scripts is left off the label. The QR code and the readable code are always printed.
