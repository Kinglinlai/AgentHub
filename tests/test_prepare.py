import sqlite3
from contextlib import closing

import duckdb
import pytest

from agenthub.experiments.pilot import load
from agenthub.experiments.prepare import collect, digest, family, write_cache
from agenthub.experiments.source import ensure_files


def test_audit_with_missing_ids_and_no_test_labels(tmp_path):
    # The test file only has a query column. Reading any test outcome fails.
    with duckdb.connect(config={"threads": 1}) as db:
        db.execute("CREATE TABLE training(task_name VARCHAR, task_id VARCHAR, query VARCHAR, "
                   "metric VARCHAR, model_name VARCHAR, performance DOUBLE, response_time DOUBLE)")
        db.execute("""
            INSERT INTO training
            SELECT 'math', NULL, 'question ' || i, 'em_mc', w, 1, 1.25
            FROM range(10) t(i), (VALUES ('s'), ('p')) AS names(w)
            WHERE NOT (i=3 AND w='s')
        """)
        db.execute("""
            INSERT INTO training VALUES
                ('math', NULL, 'question 1', 'em_mc', 'p', 1, 0.5),
                ('unrelated', '5', 'QUESTION   5', 'em_mc', 's', 0, 0.1),
                ('unrelated', '5', 'QUESTION   5', 'em_mc', 'p', 0, 0.3),
                ('ignored', 'a', 'free form', 'f1_score', 's', 0.5, 1)
        """)
        db.execute("UPDATE training SET response_time=0 WHERE query='question 2' AND model_name='s'")
        db.execute("UPDATE training SET performance=0.5 WHERE query='question 4' AND model_name='p'")
        db.execute("COPY training TO ? (FORMAT PARQUET)", [str(tmp_path / "train.parquet")])
        db.execute("COPY (SELECT '  QUESTION  0' AS query) TO ? (FORMAT PARQUET)",
                   [str(tmp_path / "test.parquet")])
        kept, split, audit = collect(db, tmp_path, ("s", "p"), 42)
        assert collect(db, tmp_path, ("s", "p"), 42)[1] == split
        assert audit["disposition"] == {
            "test_overlap": 1, "repeat_prompt": 1, "ambiguous_pair": 1,
            "nonbinary": 1, "missing_candidate": 1, "invalid_time": 1, "retained": 5,
        }
        assert digest("question 0") not in kept
        assert audit["sizes"] == {"fit": 4, "validation": 1}
        assert kept[digest("question 5")].task == "math"
        with pytest.raises(ValueError, match="absent"):
            collect(db, tmp_path, ("s", "unknown"), 42)
    write_cache(tmp_path, kept, split, audit)
    with closing(sqlite3.connect(tmp_path / "development.sqlite")) as db:
        assert db.execute("SELECT count(*) FROM outcomes").fetchone()[0] == 10
        assert [r[1] for r in db.execute("PRAGMA table_info(requests)")] == [
            "id", "split", "prompt", "family"]
    cfg = {"standard": "s", "premium": "p", "split_seed": 42}
    fit, validation = load(tmp_path, cfg)
    assert (len(fit), len(validation)) == (4, 1)
    with pytest.raises(ValueError, match="settings"):
        load(tmp_path, cfg | {"split_seed": 0})


def test_offline_sources_fail_closed(tmp_path):
    with pytest.raises(FileNotFoundError):
        ensure_files(tmp_path, offline=True)
    (tmp_path / "train.parquet").write_bytes(b"damaged")
    with pytest.raises(ValueError, match="Checksum"):
        ensure_files(tmp_path, offline=True)


def test_format_visible_in_request():
    assert family("## Options:\nA. Yes\nB. No") == "binary"
    assert family("(A) one\n(B) two\n(C) three") == "short_choice"
    assert family("A. a\nB. b\nC. c\nD. d\nE. e") == "extended_choice"
    assert family("Just a statement") == "other"
    assert digest("ＣＡＦÉ  au\nlait") == digest("café au lait")
