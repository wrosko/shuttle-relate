# Real data: the NTSB aviation accident database

Every other number in this repository is on data the team generated. This is one run on
real, public data whose column names were not chosen by us: `ev_highest_injury`, `far_part`,
`inj_person_category`, `afm_hrs_since`, codes such as `FATL`, `NUSN` and `Flig`.

**Result in one line:** on this graph a plain agent with the full schema was already right on
almost everything (69 of 70 strict, 70 of 70 checked by hand), so shuttle could not win on
accuracy; it cost 1.4 to 2.6 times as much per first ask as the plain agent's first run. What did hold up: the field
meanings `shuttle describe` drafted from the data matched the NTSB's own data dictionary on
57 of 60 sampled fields, and asking the same questions again from memory was the fastest
condition (median 4.9 s). The measurement also found a bug (below), now fixed.

## The dataset

| | |
| --- | --- |
| Publisher | National Transportation Safety Board (US federal government) |
| File | `avall.zip` from <https://data.ntsb.gov/avdata>, downloaded 2026-12-09 (no sign-up or key) |
| Licence | US federal government work, public domain (17 U.S.C. § 105); details in [data/ntsb/README.md](../data/ntsb/README.md) |
| Subset | every event with `ev_year` 2022 (1,687 events, US and foreign) and their rows in six linked tables, plus the `states` and `Country` lookups |
| Graph | 18,579 nodes, 19,505 relationships, 8 labels, 4 relationship types, 159 properties |
| Names | table and column names kept as published; each foreign key is a relationship named after its key column (`(aircraft)-[:EV_ID]->(events)`, `(engines)-[:AIRCRAFT_KEY]->(aircraft)`, ...) |
| Left out | columns that name or locate a person or an aircraft, the crew, flight-time and narrative tables, and the data dictionary itself (the drafts are scored against it) |

Why this one: openly licensed, several tables where the joins matter (an injury count sits
on `injury`, keyed to an aircraft, keyed to an event), cryptic real names, and an official
data dictionary that defines every column and code. No natural-person records are loaded.

Rebuild:

```sh
uv run shuttle store load data/ntsb/ntsb-2022.jsonl.gz --out stores/ntsb.rl   # committed dump, 0.5 MB
# or from the source: download avall.zip, unzip, then
uv run --with access-parser==0.0.6 python scripts/ntsb_dump.py --mdb avall.mdb --year 2022 \
    --out data/ntsb/ntsb-2022.jsonl.gz
```

## The questions

40 questions an analyst might ask, written for this run (`bench/sets/ntsb.jsonl`, 30 first
asks, 3 of them unanswerable; `bench/sets/ntsb2.jsonl`, 10 rewordings of earlier ones, 6 of
them with other values). Counts and filters on coded values (`FATL`, `IMC`, Part `135`,
`Sa`), top-n, joins across two and three tables (engine type to aircraft to event, injury
rows to aircraft), two date ranges. Each gold query was written by hand and its codes checked
against the data dictionary; gold rows come from the store. The same scorer as every bench
set. Nothing was tuned on these questions; the harness and prompts are unchanged (the agent's
system prompt still says "a company's operational data", in every arm).

## Results

Agent `claude-haiku-5-5`, `bench/` as committed; decisions `google/gemini-decision-1`;
drafting `claude-opus-5-5` (the default describer). Strict = the bench scorer. In brackets,
after a hand check of every strict miss (11 misses, read by the agent that ran the study, a
model, not a person).

| Condition | First asks (n = 30) | Rewordings (n = 10) | $ per question (first / reworded) | Median s | From memory |
| --- | --- | --- | --- | --- | --- |
| (i) plain agent: full schema + read-only Cypher, run 1 | 29 (30) | 10 | 0.0012 / 0.0010 | 6.3 / 5.4 | - |
| (i) plain agent, run 2 | 30 | 10 | 0.0008 / 0.0007 | 6.3 / 5.5 | - |
| (ii) shuttle teach, no meanings | 30 | 8 (10) | 0.0017 / 0.0015 | 7.5 / 8.4 | 0 / 1 |
| (iii) shuttle teach, drafted meanings, run 1 | 29 (30†) | 9 (10†) | 0.0031 / 0.0023 | 7.1 / 7.4 | 0 / 1 |
| (iii) shuttle teach, drafted meanings, run 2 | 28 (30†) | 9 (10†) | 0.0030 / 0.0022 | 7.2 / 7.1 | 0 / 2 |
| (iv) the same 40 asked again on (iii) run 1's memory | 29 (30†) | 9 (10†) | 0.0016 / 0.0012 | 4.9 / 5.8 | 17 / 4 |

Drafting the meanings, once per memory: $0.45 to $0.49 (Opus, 2 or 3 calls, about 2 minutes,
171 schema elements and 184 coded values). All three unanswerable questions were declined in
every condition. Per-condition tables: `bench/summary/ntsb-runs.csv`.

† The answer was 325 where the gold says 329, for "events with at least one fatality". The
data disagrees with itself: 4 of the 329 events whose `ev_highest_injury` is `FATL` have
`inj_tot_f` = 0. With drafted meanings in front of it the agent counted `inj_tot_f >= 1`
every time; the plain agent used the code every time. Both are defensible readings; the
agent's claim that the two counts agree was not (its check query filtered first).

What the hand check also accepted: an answer that merged `CESSNA` and `Cessna ` (396 against
395), countries given as codes (`AU`) instead of names, and "the most records" read as events
rather than aircraft.

## Drafted meanings against the official dictionary

60 of the 126 drafted property meanings that have an official description were sampled (seed
7) and compared with the dictionary's short description, definition and code list. Judged by
a model (the agent that ran the study) with the cryptic twin's rubric; no person checked
them.

| Right | Partly | Wrong |
| --- | --- | --- |
| 57 | 2 | 1 |

Three examples:

| Field | Official (NTSB data dictionary) | Drafted from the data | Verdict |
| --- | --- | --- | --- |
| `events.ev_highest_injury` | Event Highest Injury: the highest level of injury among all injuries sustained as a result of the event (`FATL` Fatal, `SERS` Serious, `MINR` Minor, `NONE`) | "Most severe injury suffered by anyone in the event" with `FATL` = fatal, `SERS` = serious, ... | right |
| `events.wx_obs_dist` | Distance from the weather reporting station to the event site, in nautical miles | "Distance from the event to the weather reporting station, in miles" | partly: the unit |
| `aircraft.afm_hrs_since` | Whether total airframe hours were measured at the last inspection (`INSP`) or at the time of the accident (`ACCI`) | "whether airframe hours are reported" (confidence 0.3) | wrong; the 2022 rows hold `N` and `Y`, codes the dictionary does not list |

The coded values read well too: `far_part` `NUSN` "non-US non-commercial", `eng_type` `TS`
"turboshaft", `inj_person_category` `Flig` "flight crew". In that last case the data and the
dictionary disagree (the dictionary lists `PLT`, `PAX`, ...; the 2022 rows hold `Flig`,
`Pass`, `Cabi`, `LapC`), and the draft followed the data.

## What went wrong

- **A bug, found by this run.** Every first `ask` in the shuttle arms failed with a tool
  error when the agent gave no `caller`: the MCP SDK raises `ValueError` for the request
  context when a tool is called in process (as `bench/` does), and `_client_name` caught only
  `AttributeError`. The agent recovered by asking again with a caller, at the cost of a turn.
  Fixed in this change with a test; the table above is after the fix. Before it, (ii) scored
  30 and 10 at $0.0024 and $0.0019 per question, and (iii) 29 of 30 at $0.0045. Earlier
  teach-mode rows in [measurements.md](measurements.md) may have paid the same extra turn.
- **The plain agent is at the ceiling.** NTSB codes are cryptic but mnemonic (`FATL`, `DEST`,
  `HELI`, `IMC`), and the agent samples values before it filters. These questions do not
  separate the arms; harder ones (multi-hop with ambiguous codes) would be needed.
- **Little reuse.** Rewordings were answered from memory 1 or 2 times in 10; the agent often
  got a stored query back and still ran its own. Asked the same questions again, 21 of 40
  came from memory.
- **A wrong reuse, visible in the explorer.** In an earlier run, "How many aircraft were
  substantially damaged?" was served the stored query for "destroyed" with `DEST` bound; the
  agent noticed and wrote its own. The stored query's page carries the blind-spot note "reads
  1 of 4 values of aircraft.damage".
- **Meanings change the reading.** With meanings, the agent preferred the count field over the
  code for "at least one fatality" (above). Meanings make an agent more literal, which is not
  always closer to the gold.

## Reproduce

```sh
uv run shuttle store load data/ntsb/ntsb-2022.jsonl.gz --out stores/ntsb.rl
cd bench
uv run python -m agent_bench run --arm plain --set sets/ntsb.jsonl --store ../stores/ntsb.rl --name plain-ntsb
uv run python -m agent_bench run --arm shuttle --mode teach --set sets/ntsb.jsonl --store ../stores/ntsb.rl --name teach-ntsb
uv run python -m agent_bench run --arm shuttle --mode teach --set sets/ntsb2.jsonl --store ../stores/ntsb.rl \
    --memory runs/memory/teach-ntsb.rl --name teach-ntsb2
(cd .. && uv run shuttle describe --store stores/ntsb.rl --ledger bench/runs/memory/meanings-ntsb.rl)
uv run python -m agent_bench run --arm shuttle --mode teach --set sets/ntsb.jsonl --store ../stores/ntsb.rl \
    --memory runs/memory/meanings-ntsb.rl --name meanings-ntsb
# then sets/ntsb2.jsonl on the same memory, then both sets again on it (names again-ntsb, again-ntsb2)
```

A `.rl` file admits one connection: run the arms one after another, or each on its own copy
of the store in a folder of its own (the file name gives the graph its name, `ntsb`, which
the drafted meanings are keyed on). Total spend for every run here, including the runs before
the fix and three drafting runs: Anthropic $1.89, OpenRouter $0.20.
