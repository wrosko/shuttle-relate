# NTSB aviation accident data, 2022 (real public data)

`ntsb-2022.jsonl.gz` is a portable graph dump (`shuttle store load`) of one year of the US
National Transportation Safety Board's aviation accident database: every event with
`ev_year` 2022 (1,687 events, US and foreign), the rows of six linked tables that belong to
them, and two lookup tables. 18,579 nodes, 19,505 relationships, about 0.5 MB.

## Source and licence

- Publisher: National Transportation Safety Board (NTSB), an agency of the US federal
  government.
- Downloaded from the NTSB's public download directory, <https://data.ntsb.gov/avdata>, file
  `avall.zip` (Microsoft Access database `avall.mdb`, events from 2008 on), 2026-12-09.
  No sign-up, key or terms page. The data dictionary (`eadmspub.pdf` on the same page, and the
  `eADMSPUB_DataDictionary` table inside `avall.mdb`) defines every column and code.
- Licence: a work of the US federal government, not subject to copyright in the United States
  (17 U.S.C. § 105); public domain. NTSB's own catalogue (<https://data.ntsb.gov/data.json>)
  lists the "NTSB Aviation Safety Investigation Data" as public access; its derived
  statistics are published under the US Public Domain label
  (<https://www.usa.gov/publicdomain/label/1.0/>).
- Attribution (courtesy, not required): "Source: National Transportation Safety Board,
  Aviation Accident Database (avall.mdb), downloaded 2026-12-09; subset and graph conversion
  by the shuttle project." The NTSB does not endorse this project.

| File | Bytes | SHA-256 |
| --- | --- | --- |
| `avall.zip` as downloaded | 97,442,775 | `a081a3005de281bb8e260be4b1be31435918ed2853d322b5a455995c23345103` |
| `avall.mdb` inside it | 565,739,520 | `2137d18f499372f5abbd42a6a862d1933504803dddc3069212daafbaf7b4c657` |

NTSB updates `avall.zip` monthly, so a later download gives a slightly different graph.

## What is in the graph

Labels are the table names and properties the column names, unchanged: `events`, `aircraft`,
`engines`, `Findings`, `Events_Sequence`, `injury`, `states`, `Country`. Each foreign key is a
relationship named after its key column: `(aircraft)-[:EV_ID]->(events)`,
`(engines|Findings|Events_Sequence|injury)-[:AIRCRAFT_KEY]->(aircraft)`,
`(events)-[:EV_STATE]->(states)`, `(events)-[:EV_COUNTRY]->(Country)`.

Left out, on purpose: columns that name or locate a person or a single aircraft (owner and
operator names and addresses, registration and serial numbers, site coordinates and zip
code), the record-keeping columns `lchg_date` and `lchg_userid`, the raw `metar` text, and the
tables `Flight_Crew`, `flight_time` and `narratives`. The data dictionary and code tables are
not loaded: drafted field meanings are scored against them.

## Rebuild

```sh
# 1. download avall.zip from https://data.ntsb.gov/avdata into an empty folder outside the
#    repository, and unzip it (one file: avall.mdb)
# 2. convert (access-parser reads the .mdb; it is added for this one run, not a dependency)
uv run --with access-parser==0.0.6 python scripts/ntsb_dump.py \
    --mdb /path/to/avall.mdb --year 2022 --out data/ntsb/ntsb-2022.jsonl.gz
# 3. build the store
uv run shuttle store load data/ntsb/ntsb-2022.jsonl.gz --out stores/ntsb.rl
```

The question sets are `bench/sets/ntsb.jsonl` and `bench/sets/ntsb2.jsonl`; results and how
they were run are in [docs/real-data.md](../../docs/real-data.md).
