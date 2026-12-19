import subprocess

import pytest

from survivalai import pg


class Done:
    def __init__(self, code=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def test_psql_runs_inside_the_container_one_transaction_per_statement():
    seen = {}

    def runner(cmd, **kw):
        seen["cmd"] = cmd
        return Done(out="ok\n")

    assert pg.psql("SELECT 1", "SELECT 2", runner=runner) == "ok\n"
    cmd = seen["cmd"]
    assert cmd[:4] == ["docker", "exec", "-i", "survivalai-postgres"]
    assert cmd[cmd.index("-U") + 1] == "survivalai" and cmd[cmd.index("-d") + 1] == "vectors"
    assert [cmd[i + 1] for i, x in enumerate(cmd) if x == "-c"] == ["SELECT 1", "SELECT 2"]


def test_psql_errors_are_raised():
    with pytest.raises(pg.PGError, match="relation"):
        pg.psql("SELECT 1", runner=lambda c, **k: Done(1, err="ERROR: relation does not exist"))
    with pytest.raises(pg.PGError):
        pg.psql("SELECT 1", runner=lambda c, **k: (_ for _ in ()).throw(
            subprocess.TimeoutExpired("psql", 1)))


def test_finalize_without_table_does_nothing():
    calls = []

    def run(*s):
        calls.append(s)
        return "f\n"

    assert pg.finalize(log=lambda m: None, run=run) == {"deleted": 0}
    assert len(calls) == 1


def test_finalize_order_and_settings():
    calls = []

    def run(*s):
        calls.append(" ".join(s))
        return "t\n" if "to_regclass" in s[0] else ("12\n" if "DELETE" in s[0] else "")

    assert pg.finalize(log=lambda m: None, run=run) == {"deleted": 12}
    assert "VACUUM ANALYZE" in calls[2]
    assert "maintenance_work_mem" in calls[3] and "max_parallel_maintenance_workers" in calls[3]
    assert pg.VECTOR_INDEX_SQL in calls[3]
    assert pg.TEXT_INDEX_SQL in calls[4]


def test_counts_parse_rows_and_size():
    def run(*s):
        if "to_regclass" in s[0]:
            return "t\n"
        return "abc|18521\ndef|1300000\nsize|9123\n"

    counts, size = pg.counts(["abc", "def"], run=run)
    assert counts == {"abc": 18521, "def": 1300000} and size == 9123


def test_maintenance_memory_fits_in_container_shared_memory():
    import re
    from pathlib import Path
    assert 256 <= pg.maintenance_mem_mb() <= pg.MAX_MAINTENANCE_MB
    compose = (Path(__file__).parent.parent / "docker-compose.yml").read_text()
    shm_gb = int(re.search(r"shm_size: (\d+)g", compose).group(1))
    assert pg.MAX_MAINTENANCE_MB <= shm_gb * 1024 * 0.8   # clear margin below /dev/shm
