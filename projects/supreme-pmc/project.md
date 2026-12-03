# SUPREME_PMC

Tactical hybrid RTS: a SimCity-style planner, an RTS commander, and a cyber hacker, in one
tactic game. Unity 6.3 LTS, C#, built-in render pipeline.

## Where things live
- Code/asset root: `~/Documents/SUPREME_PMC`
- Tracking: `AGENTS.md`
- Design: `SPMC_SPECS/` (172 notes)
- Content: `Ressources/spmc.db` (single SQLite: text + binaries)

## Conventions
- The project is READ-ONLY for the agent; only the Unity editor writes the project.
- Edits to `.cs` go through the editor, never raw.

## Goal
Ship the first playable vertical slice: 9 soldiers, a NavMesh, one order, one enemy, one
counter-attack, one death — each step with its criterion and its proof.
