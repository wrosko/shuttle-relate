"""The NTSB loader (`scripts/ntsb_dump.py`) on a tiny hand-written fixture: real column names
kept, foreign keys as relationships, dropped columns gone, the dump loads and verifies."""

import datetime
import importlib.util
import pathlib

import relate

from shuttle.graph.dumpio import load_dump

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "ntsb_dump.py"
spec = importlib.util.spec_from_file_location("ntsb_dump", SCRIPT)
ntsb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ntsb)


def fixture() -> dict[str, list[dict]]:
    """Two events of 2022 and one of 2021; values typed as the .mdb reader returns them."""
    ev = {
        "ev_id": "",
        "ev_year": 2022,
        "ev_date": "2022-07-04 00:00:00",
        "ev_type": "ACC",
        "ev_state": "AK",
        "ev_country": "USA",
        "ev_highest_injury": "FATL",
        "inj_tot_f": 2,
        "altimeter": 30.190000534057617,
        "dec_latitude": 61.2,
        "lchg_userid": "abcd",
        "wx_int_precip": None,
    }
    events = [
        {**ev, "ev_id": "20220704X00001"},
        {**ev, "ev_id": "20220801X00002", "ev_state": None, "ev_country": "CA", "inj_tot_f": 0},
        {**ev, "ev_id": "20210101X00003", "ev_year": 2021},
    ]
    aircraft = [
        {"ev_id": "20220704X00001", "Aircraft_Key": 1, "far_part": "091", "damage": "DEST",
         "regis_no": "N123", "owner_acft": "someone", "unmanned": False},
        {"ev_id": "20220704X00001", "Aircraft_Key": 2, "far_part": "135", "damage": "SUBS",
         "regis_no": "N456", "owner_acft": "", "unmanned": False},
        {"ev_id": "20210101X00003", "Aircraft_Key": 1, "far_part": "091", "damage": "MINR",
         "regis_no": "N789", "owner_acft": "", "unmanned": False},
    ]  # fmt: skip
    engines = [{"ev_id": "20220704X00001", "Aircraft_Key": 2, "eng_no": 1, "eng_type": "TP"}]
    injury = [
        {"ev_id": "20220704X00001", "Aircraft_Key": 1, "inj_person_category": "Flig",
         "injury_level": "FATL", "inj_person_count": 2, "lchg_date": "2025-01-01 10:00:00"},
    ]  # fmt: skip
    return {
        "events": events,
        "aircraft": aircraft,
        "engines": engines,
        "Findings": [],
        "Events_Sequence": [],
        "injury": injury,
        "states": [{"state": "AK", "name": "ALASKA    ", "faa_region": "AL"}],
        "Country": [
            {"COUNTRY_CODE": "USA", "COUNTRY_NAME": "United States"},
            {"COUNTRY_CODE": "CA", "COUNTRY_NAME": "Canada"},
        ],
    }


def test_clean_keeps_codes_and_types():
    assert ntsb.clean("091") == "091"
    assert ntsb.clean("  ") is None
    assert ntsb.clean("2022-07-04 00:00:00") == {"$date": "2022-07-04"}
    assert ntsb.clean("2022-07-04 10:00:00") == "2022-07-04 10:00:00"
    assert ntsb.clean(30.190000534057617) == 30.19
    assert ntsb.clean(False) is False


def test_build_and_load(tmp_path):
    records = ntsb.build_records(fixture(), 2022)
    nodes = [r for r in records if "n" in r]
    rels = [r for r in records if "r" in r]
    labels = sorted(r["l"][0] for r in nodes)
    assert labels.count("events") == 2 and labels.count("aircraft") == 2
    assert labels.count("engines") == 1 and labels.count("injury") == 1
    assert sorted(r["r"][1] for r in rels) == [
        "AIRCRAFT_KEY",
        "AIRCRAFT_KEY",
        "EV_COUNTRY",
        "EV_COUNTRY",
        "EV_ID",
        "EV_ID",
        "EV_STATE",
    ]
    props = {k for r in nodes for k in r["p"]}
    assert {"far_part", "ev_highest_injury", "inj_person_count", "Aircraft_Key"} <= props
    assert not props & {"regis_no", "owner_acft", "dec_latitude", "lchg_userid", "lchg_date"}
    assert "wx_int_precip" not in props  # empty in every kept row

    dump = tmp_path / "ntsb-fixture.jsonl.gz"
    header = ntsb.write_dump(records, dump, "ntsb-fixture")
    assert header["nodes"] == len(nodes) and header["rels"] == len(rels)
    store = tmp_path / "ntsb.rl"
    assert load_dump(dump, store)["ok"]
    c = relate.connect(database=str(store), read_only=True)
    try:
        row = c.execute(
            "MATCH (g:engines)-[:AIRCRAFT_KEY]->(a:aircraft)-[:EV_ID]->(e:events)-[:EV_STATE]->"
            "(s:states) RETURN a.far_part AS part, e.ev_date AS d, e.altimeter AS alt, s.name AS s"
        ).data()
    finally:
        c.close()
    assert row == [{"part": "135", "d": datetime.date(2022, 7, 4), "alt": 30.19, "s": "ALASKA    "}]
