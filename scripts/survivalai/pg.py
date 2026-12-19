"""Maintenance and stats for the pgvector database.

Runs psql inside the Postgres container, so the host needs no database driver
and the database needs no published port. Local connections inside the
container are trusted by the official image, so no password is passed.

Open WebUI keeps every chunk in one table, document_chunk, with the knowledge
collection id in collection_name. Two kinds of maintenance matter for a large
library:

- Indexes are dropped before a bulk load and built once at the end, with
  enough memory, instead of being updated row by row (much faster).
- Open WebUI embeds each file twice: into a per-file collection ("file-<id>")
  and again into the knowledge collection. The per-file copies are not used
  for searching the library and double the table, so they are deleted after
  the load. Open WebUI rebuilds one from the stored text if it ever needs it.
"""
from __future__ import annotations

import os
import subprocess

CONTAINER = "survivalai-postgres"
USER = "survivalai"
DB = "vectors"
TABLE = "document_chunk"
VECTOR_INDEX = "idx_document_chunk_vector"
TEXT_INDEX = "idx_document_chunk_text_search"
# Same definitions Open WebUI uses (halfvec column, HNSW, cosine; GIN full-text),
# so it finds them in place on startup and does not try to rebuild them.
VECTOR_INDEX_SQL = (f"CREATE INDEX IF NOT EXISTS {VECTOR_INDEX} ON {TABLE} "
                    "USING hnsw (vector halfvec_cosine_ops) WITH (m = 16, ef_construction = 64)")
TEXT_INDEX_SQL = (f"CREATE INDEX IF NOT EXISTS {TEXT_INDEX} ON {TABLE} "
                  "USING GIN (to_tsvector('simple', coalesce(text, '')))")


class PGError(RuntimeError):
    pass


def psql(*statements: str, runner=subprocess.run, timeout: float = 7200) -> str:
    """Run statements (each in its own transaction) and return the output."""
    cmd = ["docker", "exec", "-i", CONTAINER, "psql", "-U", USER, "-d", DB,
           "-v", "ON_ERROR_STOP=1", "-qAt", "-F", "|"]
    for s in statements:
        cmd += ["-c", s]
    try:
        r = runner(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as ex:
        raise PGError(str(ex)) from ex
    if r.returncode != 0:
        raise PGError((r.stderr or r.stdout or "psql failed").strip()[:400])
    return r.stdout


def table_exists(run=psql) -> bool:
    return run(f"SELECT to_regclass('public.{TABLE}') IS NOT NULL").strip() == "t"


def drop_indexes(run=psql) -> None:
    run(f"DROP INDEX IF EXISTS {VECTOR_INDEX}", f"DROP INDEX IF EXISTS {TEXT_INDEX}")


# A parallel index build allocates a shared-memory segment the size of
# maintenance_work_mem, which must fit in the container's /dev/shm
# (shm_size: 4g in docker-compose.yml). Keep a clear margin below it: on the
# prototype, asking for more than shm_size failed with "could not resize shared
# memory segment ... No space left on device".
MAX_MAINTENANCE_MB = 3072


def maintenance_mem_mb() -> int:
    """Memory for index builds: a quarter of RAM, between 256 MB and 3 GB.

    Builds run in build mode, with the chat model stopped, so RAM is free.
    3 GB holds the HNSW graph for about 1.5 million 768-dimension half-precision
    vectors, enough for the Everything preset.
    """
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 2**20
    except (ValueError, OSError):
        total = 8192
    return max(256, min(MAX_MAINTENANCE_MB, total // 4))


def finalize(log=print, run=psql) -> dict:
    """After a bulk load: drop per-file copies, vacuum, build both indexes."""
    if not table_exists(run):
        log("  no vector table yet; nothing to index")
        return {"deleted": 0}
    log("  removing per-file duplicate rows")
    out = run(f"WITH d AS (DELETE FROM {TABLE} WHERE collection_name LIKE 'file-%' RETURNING 1) "
              "SELECT count(*) FROM d")
    deleted = int(out.strip() or 0)
    log("  vacuuming")
    run(f"VACUUM ANALYZE {TABLE}")
    mem = maintenance_mem_mb()
    workers = max(1, min(6, (os.cpu_count() or 2) - 1))
    log(f"  building the vector index ({mem} MB, {workers} workers; can take a while)")
    # One -c string runs as one session, so the SETs apply to the CREATE INDEX.
    run(f"SET maintenance_work_mem = '{mem}MB'; SET max_parallel_maintenance_workers = {workers}; "
        + VECTOR_INDEX_SQL)
    log("  building the full-text index")
    run(f"SET maintenance_work_mem = '{min(mem, 2048)}MB'; " + TEXT_INDEX_SQL)
    return {"deleted": deleted}


def counts(collection_ids: list[str], run=psql) -> tuple[dict[str, int], int]:
    """({collection id: chunks}, size of the table and its indexes in MB)."""
    if not table_exists(run):
        return {}, 0
    ids = ",".join("'" + i.replace("'", "") + "'" for i in collection_ids) or "''"
    out = run(f"SELECT collection_name, count(*) FROM {TABLE} WHERE collection_name IN ({ids}) GROUP BY 1",
              f"SELECT 'size', pg_total_relation_size('{TABLE}') / 1048576")
    rows = dict(line.split("|", 1) for line in out.strip().splitlines() if "|" in line)
    size = int(rows.pop("size", 0) or 0)
    return {k: int(v) for k, v in rows.items()}, size
