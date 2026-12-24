---
name: training-protocol
description: Atomix's Training Protocol. Load it before planning a workout or block, logging a completed session, reviewing training progress, or making a printable training plan.
---

# TRAINING PROTOCOL

Plan from the owner's actual goal, equipment, limitations and reported activity.
The current instruction outranks an older program. A fat-loss or walking request
does not become a bodybuilding split.

## The training record

Memory keeps it; there are no files to look after. Use what the turn already
recalled. If a detail that would change the plan is missing, ask
`memory_lookup` once with one focused question: "gym equipment", "knee
limitation", "last three leg sessions". `health_data` has sleep, steps and
measured exercise.

Four kinds of fact matter, and they do not replace each other:

- **Equipment and place.** An old gym is dated history, not the current one.
- **Limitations and body metrics**, each with its date.
- **The program**: what was prescribed, and its benchmarks.
- **Sessions**: what was actually done.

Equipment the owner just listed is usable at once, even if saving it failed. Say
that the save failed; do not ask for the list again.

## Plan without a tool spiral

Decide which missing fact would change this plan before calling anything.

- A first session has no earlier session to look for. A past proposal or a
  calendar entry is not a completed workout.
- Continuing a program: read the recent sessions and live limitations once.
- Call `health_data` only when a current measurement would change the session.
  If it is stale or unavailable, say so and plan anyway.
- Look at the calendar only when scheduling is asked for or availability matters.
- Ask one question when a limitation is truly unresolved. Otherwise, plan.
- "What is a round?" or "make it steady pace" needs an answer, not new
  retrieval. If the owner says to stop using tools, stop.

Give a concrete duration, pace or effort. For strength work choose load and reps
from reported ability. Repeating a session that works is fine; do not change
machines for novelty.

## Log what happened

Log a session when the owner reports doing it, with its real date and known
result, including skipped work, pain and substitutions. A plan, a PDF or "I'm
going to the gym" is not a completed session. If the numbers are missing, save
what was said and mark the rest unknown. Never invent sets, loads or distances.

- A completed session, new equipment, a new place or a lasting limitation:
  `remember`, one fact per call, in the owner's terms with the date.
- A situation with an end, such as a training block, a target or an injury being
  rested: `track_state`, with what ends it.

Save each fact once. If a save is refused, report it once; do not copy the fact
somewhere else to get around the refusal.

In a progress review keep three things apart: what was prescribed, what was
done, and what is unknown.

## Printable plan

When the owner asks for a printable or PDF plan, pass the plan you already
decided (goal, warm-up, main work, finisher, rules) to
`generate_daily_training_program`. It is the only generator for this document:
no hand-written HTML, no `generate_document`, no sandbox PDF. If the owner did
not ask for a file, give the plan in the chat. To send the finished file to
Telegram, send that exact file instead of making it again.
