from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import psycopg

from app.core.config import settings

SCHEMA = "mediatrust_search_benchmark"


def vector_literal(values: np.ndarray) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"


def timed(cursor, sql, params=None) -> tuple[float, list]:
    start = time.perf_counter()
    cursor.execute(sql, params)
    rows = cursor.fetchall()
    return (time.perf_counter() - start) * 1000, rows


def summary(values: list[float]) -> dict:
    ordered = sorted(values)
    return {"p50_ms": round(statistics.median(ordered), 2),
            "p95_ms": round(ordered[max(0, int(round(0.95 * len(ordered))) - 1)], 2),
            "max_ms": round(ordered[-1], 2)}


def main():
    parser = argparse.ArgumentParser(description="Mesure la latence de recherche selon la taille de l'index.")
    parser.add_argument("--database-url", default=settings.database_url)
    parser.add_argument("--sizes", default="10000,50000,100000")
    parser.add_argument("--queries", type=int, default=30)
    parser.add_argument("--pool", type=int, default=settings.embedding_candidate_pool)
    parser.add_argument("--ef-search", type=int, default=max(settings.hnsw_ef_search, settings.embedding_candidate_pool))
    parser.add_argument("--out", type=Path, default=Path("reports/evaluation"))
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--mlflow", action="store_true")
    parser.add_argument("--seed", type=int, default=6)
    parser.add_argument("--log-json", type=Path,
                        help="Journalise dans MLflow un résultat déjà mesuré (JSON) sans relancer le banc d'essai")
    args = parser.parse_args()

    if args.log_json:
        results = json.loads(args.log_json.read_text(encoding="utf-8"))
        log_to_mlflow(results, args.log_json.with_suffix(".md"))
        return

    sizes = sorted(int(x) for x in args.sizes.split(","))
    url = args.database_url.replace("postgresql+psycopg://", "postgresql://")
    rng = np.random.default_rng(args.seed)
    queries = rng.normal(size=(args.queries, 2048)).astype(np.float32)
    queries /= np.linalg.norm(queries, axis=1, keepdims=True)
    query_hashes = [f"{int(rng.integers(0, 2**63)):016x}" for _ in range(args.queries)]

    results = {"run": datetime.now(timezone.utc).isoformat(), "pool": args.pool, "ef_search": args.ef_search,
               "queries": args.queries, "sizes": []}
    with psycopg.connect(url, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
        cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        version_text = cur.fetchone()[0]
        version = tuple(int(p) for p in version_text.split(".") if p.isdigit())
        cur.execute("SELECT version()")
        results["postgres"] = cur.fetchone()[0]
        results["pgvector"] = version_text
        hnsw = version >= (0, 7)
        if not hnsw:
            print(f"pgvector {version_text} < 0.7: la partie HNSW est ignorée (halfvec indisponible).")

        cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        cur.execute(f"CREATE SCHEMA {SCHEMA}")
        cur.execute(f"CREATE TABLE {SCHEMA}.items (id bigserial PRIMARY KEY, vector vector(2048) NOT NULL, "
                    "phash varchar(64) NOT NULL, dhash varchar(64) NOT NULL)")
        current = 0
        try:
            for size in sizes:
                missing = size - current
                print(f"Insertion de {missing} vecteurs synthétiques (total {size})...")
                start = time.perf_counter()
                # Generated server-side: the outer reference forces one array per row.
                cur.execute(
                    f"INSERT INTO {SCHEMA}.items (vector, phash, dhash) "
                    "SELECT (SELECT array_agg(random() - 0.5) FROM generate_series(1, 2048) WHERE g.i IS NOT NULL)"
                    "::vector(2048), "
                    "lpad(to_hex((random() * 4294967295)::bigint), 8, '0') || "
                    "lpad(to_hex((random() * 4294967295)::bigint), 8, '0'), "
                    "lpad(to_hex((random() * 4294967295)::bigint), 8, '0') || "
                    "lpad(to_hex((random() * 4294967295)::bigint), 8, '0') "
                    "FROM generate_series(1, %s) AS g(i)", (missing,))
                insert_s = time.perf_counter() - start
                current = size
                cur.execute(f"ANALYZE {SCHEMA}.items")
                entry = {"size": size, "insert_s": round(insert_s, 1)}

                exact_times, exact_ids = [], []
                for q in queries:
                    ms, rows = timed(cur, f"SELECT id FROM {SCHEMA}.items ORDER BY vector <=> %s::vector LIMIT %s",
                                     (vector_literal(q), args.pool))
                    exact_times.append(ms)
                    exact_ids.append({r[0] for r in rows})
                entry["exact_scan"] = summary(exact_times)

                hamming_times = []
                for p_hex in query_hashes:
                    ms, _ = timed(cur,
                        f"SELECT id FROM {SCHEMA}.items "
                        "WHERE bit_count(CAST('x' || phash AS bit(64)) # CAST(%s AS bit(64))) <= %s "
                        "OR bit_count(CAST('x' || dhash AS bit(64)) # CAST(%s AS bit(64))) <= %s "
                        "ORDER BY bit_count(CAST('x' || phash AS bit(64)) # CAST(%s AS bit(64))) "
                        "+ bit_count(CAST('x' || dhash AS bit(64)) # CAST(%s AS bit(64))) LIMIT %s",
                        ("x" + p_hex, settings.phash_hamming_threshold, "x" + p_hex,
                         settings.dhash_hamming_threshold, "x" + p_hex, "x" + p_hex, args.pool))
                    hamming_times.append(ms)
                entry["sql_hamming_filter"] = summary(hamming_times)

                if hnsw:
                    cur.execute(f"DROP INDEX IF EXISTS {SCHEMA}.items_hnsw")
                    start = time.perf_counter()
                    cur.execute(f"CREATE INDEX items_hnsw ON {SCHEMA}.items USING hnsw "
                                "((vector::halfvec(2048)) halfvec_cosine_ops) WITH (m = 16, ef_construction = 64)")
                    entry["hnsw_build_s"] = round(time.perf_counter() - start, 1)
                    hnsw_times, recalls = [], []
                    with conn.transaction():
                        cur.execute(f"SET LOCAL hnsw.ef_search = {int(args.ef_search)}")
                        for q, truth in zip(queries, exact_ids):
                            ms, rows = timed(cur,
                                f"SELECT id FROM {SCHEMA}.items ORDER BY vector::halfvec(2048) <=> "
                                "CAST(%s AS halfvec(2048)) LIMIT %s", (vector_literal(q), args.pool))
                            hnsw_times.append(ms)
                            recalls.append(len(truth & {r[0] for r in rows}) / max(1, len(truth)))
                        cur.execute(f"EXPLAIN SELECT id FROM {SCHEMA}.items ORDER BY vector::halfvec(2048) <=> "
                                    "CAST(%s AS halfvec(2048)) LIMIT %s", (vector_literal(queries[0]), args.pool))
                        entry["hnsw_plan_uses_index"] = any("items_hnsw" in r[0] for r in cur.fetchall())
                    entry["hnsw"] = summary(hnsw_times)
                    entry["hnsw_recall_at_pool_vs_exact"] = round(float(np.mean(recalls)), 4)
                results["sizes"].append(entry)
                print(json.dumps(entry))
        finally:
            if not args.keep:
                cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")

    args.out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (args.out / f"search_benchmark_{stamp}.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    lines = [f"# Banc d'essai de la recherche ({stamp})", "",
             f"PostgreSQL: {results['postgres']}  ", f"pgvector: {results['pgvector']}, pool {args.pool}, "
             f"ef_search {args.ef_search}, {args.queries} requêtes par taille. Vecteurs synthétiques.", "",
             "| Taille | Scan exact p50/p95 (ms) | HNSW p50/p95 (ms) | Rappel HNSW vs exact | Construction HNSW (s) "
             "| Filtre Hamming SQL p50/p95 (ms) |", "|---|---|---|---|---|---|"]
    for e in results["sizes"]:
        h = e.get("hnsw")
        hnsw_cell = f"{h['p50_ms']} / {h['p95_ms']}" if h else "n/a"
        lines.append(f"| {e['size']:,} | {e['exact_scan']['p50_ms']} / {e['exact_scan']['p95_ms']} | "
                     f"{hnsw_cell} | "
                     f"{e.get('hnsw_recall_at_pool_vs_exact', 'n/a')} | {e.get('hnsw_build_s', 'n/a')} | "
                     f"{e['sql_hamming_filter']['p50_ms']} / {e['sql_hamming_filter']['p95_ms']} |")
    (args.out / f"search_benchmark_{stamp}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Résultats: {args.out / f'search_benchmark_{stamp}.md'}")

    if args.mlflow:
        log_to_mlflow(results, args.out / f"search_benchmark_{stamp}.md")


def log_to_mlflow(results: dict, markdown: Path) -> None:
    import os

    import mlflow
    if not os.environ.get("MLFLOW_TRACKING_URI"):
        mlflow.set_tracking_uri("sqlite:///mlflow.db")
    mlflow.set_experiment("mediatrust-search-benchmark")
    with mlflow.start_run(run_name=f"pgvector-{results['pgvector']}"):
        mlflow.log_params({"pgvector": results["pgvector"], "pool": results["pool"],
                           "ef_search": results["ef_search"], "queries": results["queries"],
                           "postgres": results["postgres"][:200]})
        for e in results["sizes"]:
            step = e["size"]
            mlflow.log_metric("exact_scan_p50_ms", e["exact_scan"]["p50_ms"], step=step)
            mlflow.log_metric("exact_scan_p95_ms", e["exact_scan"]["p95_ms"], step=step)
            mlflow.log_metric("sql_hamming_p50_ms", e["sql_hamming_filter"]["p50_ms"], step=step)
            if "hnsw" in e:
                mlflow.log_metric("hnsw_p50_ms", e["hnsw"]["p50_ms"], step=step)
                mlflow.log_metric("hnsw_p95_ms", e["hnsw"]["p95_ms"], step=step)
                mlflow.log_metric("hnsw_recall_vs_exact", e["hnsw_recall_at_pool_vs_exact"], step=step)
                mlflow.log_metric("hnsw_build_s", e["hnsw_build_s"], step=step)
        if markdown.exists():
            mlflow.log_artifact(str(markdown))
    print("Banc d'essai journalisé dans MLflow.")


if __name__ == "__main__":
    main()
