"""scripts/new_postings_window.py: the weekly "new this week" table (reports/082, 084).

Pinned: only live rows whose employer-reported date falls inside the window count as new;
undated rows are reported apart and never counted; the --list option carries the postings."""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "new_postings_window.py"


def _load():
    spec = importlib.util.spec_from_file_location("new_postings_window", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_window_counts_only_dated_live_rows_inside_it(tmp_path):
    db = tmp_path / "snap.db"
    con = sqlite3.connect(db)
    try:
        con.execute("create table companies (id text primary key, name text)")
        con.execute("create table jobs (id text, company_id text, title text, location text, apply_channel text, "
                    "posted_at text, verified_at text, delisted_at text)")
        con.execute("insert into companies values ('unitree', '宇树科技 Unitree'), ('1x', '1X Technologies')")
        rows = [
            ("u1", "unitree", "感知算法", "杭州", "https://a/1", "2026-10-18 09:00:00", "2026-10-19 13:00:00", None),
            ("u2", "unitree", "老岗位", "杭州", "https://a/2", "2026-09-01 09:00:00", "2026-10-19 13:00:00", None),
            ("u3", "unitree", "已下架", "杭州", "https://a/3", "2026-10-17 09:00:00", "2026-10-19 13:00:00", "2026-10-18"),
            ("u4", "unitree", "无日期", "杭州", "https://a/4", None, "2026-10-19 13:00:00", None),
            ("x1", "1x", "Engineer", "Palo Alto", "https://b/1", "2026-10-13 00:00:00", "2026-10-19 13:00:00", None),
        ]
        con.executemany("insert into jobs values (?,?,?,?,?,?,?,?)", rows)
        con.commit()
    finally:
        con.close()
    out = _load().count(str(db), days=7, with_list=True)
    assert out["window"] == ["2026-10-12", "2026-10-19"]
    cn, ov = out["cn"], out["overseas"]
    assert (cn["live"], cn["new_in_window"], cn["undated"]) == (3, 1, 1)
    assert [p["title"] for p in cn["by_employer"][0]["new_postings"]] == ["感知算法"]
    assert (ov["live"], ov["new_in_window"]) == (1, 1)
    assert "new_postings" not in _load().count(str(db), days=7)["cn"]["by_employer"][0]


def test_a_posting_the_previous_list_already_carried_is_counted_apart():
    """2026-12-07: three postings of one employer and one of another were in the 11-30 list
    and came back with the same apply link and a posting date of 12-01. Listing them again
    as new would repeat last week's rows; the script marks them and counts them apart."""
    mod = _load()

    def region(postings):
        return {"employers_with_live_postings": 1, "live": 9, "new_in_window": len(postings), "undated": 0,
                "by_employer": [{"company_id": "galbot", "name": "银河通用 Galbot", "live": 9,
                                 "new_in_window": len(postings), "undated": 0, "new_postings": postings}]}

    previous = {"window": ["2026-11-23", "2026-11-30"], "overseas": region([]), "cn": region([
        {"datePosted": "2026-11-25", "title": "高级硬件工程师", "location": "北京", "apply": "https://m/1"}])}
    now = {"window": ["2026-11-30", "2026-12-07"], "overseas": region([]), "cn": region([
        {"datePosted": "2026-12-01", "title": "高级硬件工程师", "location": "北京", "apply": "https://m/1"},
        {"datePosted": "2026-12-03", "title": "日语商务专员", "location": "北京", "apply": "https://m/2"}])}
    out = mod.mark_previous(now, previous)
    cn = out["cn"]
    assert (cn["new_in_window"], cn["also_in_previous_list"], cn["new_not_in_previous_list"]) == (2, 1, 1)
    first, second = cn["by_employer"][0]["new_postings"]
    assert first["date_in_previous_list"] == "2026-11-25" and "date_in_previous_list" not in second
    assert cn["by_employer"][0]["new_not_in_previous_list"] == 1
    assert out["overseas"]["also_in_previous_list"] == 0 and out["previous_window"] == ["2026-11-23", "2026-11-30"]
    # The output names what was measured (the same link, another date) and no reason for it.
    assert "relist" not in SCRIPT.read_text(encoding="utf-8").lower().replace("relist_count", "")
