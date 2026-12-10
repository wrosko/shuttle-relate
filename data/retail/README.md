# Online Retail II, September to November 2011 (real public data)

`retail-2011-sep-nov.jsonl.gz` is a portable graph dump (`shuttle store load`) of three months
(2011-09-01 to 2011-11-30) of the transaction log of a real UK online gift wholesaler, from the
UCI Machine Learning Repository. `uv run shuttle try --data retail` builds its working copy
from it.

Online Retail II by Daqing Chen, UCI Machine Learning Repository (doi:10.24432/C5CG6D), CC BY 4.0. Subset converted to a graph by the shuttle project.

## Source and licence

- Dataset: Chen, D. (2012). *Online Retail II* [Dataset]. UCI Machine Learning Repository.
  <https://doi.org/10.24432/C5CG6D>, page <https://archive.ics.uci.edu/dataset/502/online+retail+ii>.
- Licence: Creative Commons Attribution 4.0 International (CC BY 4.0),
  <https://creativecommons.org/licenses/by/4.0/>. Changes: the rows of sheet "Year 2010-2011"
  dated 2011-09-01 to 2011-11-30 are kept and turned into a graph (below); no value is edited.
  UCI and the donor do not endorse this project.
- No personal data: customers are anonymous five-digit numbers; there are no names,
  addresses or emails.

| File | Bytes | SHA-256 |
| --- | --- | --- |
| `online+retail+ii.zip` as downloaded 2026-12-10 | 45,622,418 | `572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb` |
| `retail-2011-sep-nov.jsonl.gz` (built from it, byte-stable) | 1,198,692 | `7033fdc496261a854f079cbd637fbd97f64027d6f352e703a5240bd6f9c908b9` |

## What is in the graph

14,608 nodes and 211,532 relationships: `Invoice` 8,426 (1,136 of them cancellations),
`Product` 3,280, `Customer` 2,872, `Country` 30;
`(:Invoice)-[:CONTAINS {Quantity, Price}]->(:Product)` 195,679 (one per invoice line),
`(:Customer)-[:PLACED]->(:Invoice)` 7,427, `(:Invoice)-[:SHIPPED_TO]->(:Country)` 8,426.
Property names are the workbook's column names. Nothing is cleaned: cancellations (invoice
numbers starting with `C`, negative quantities), stock write-offs, non-product stock codes
(`POST`, `DOT`, `M`, `D`, `C2`, `BANK CHARGES`, `AMAZONFEE`, ...) and duplicate codes for one
product stay as published. See `scripts/retail_dump.py`.

Why three months: the full year (2010-12 to 2011-11, 33,321 nodes and 562,538 relationships,
3.1 MB) takes about 15 s to load on a first `shuttle try`; this window about 5 s.

## Rebuild

```sh
# 1. download into an empty folder outside the repository, and unzip (one file:
#    online_retail_II.xlsx)
curl -L -o online_retail_ii.zip https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip
# 2. convert (openpyxl reads the workbook; it is added for this one run, not a dependency)
uv run --with openpyxl==3.1.5 python scripts/retail_dump.py \
    --xlsx /path/to/online_retail_II.xlsx --name retail \
    --out data/retail/retail-2011-sep-nov.jsonl.gz
# the full year instead: --start 2010-12-01 --end 2011-12-01
```
