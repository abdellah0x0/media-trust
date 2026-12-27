# Banc d'essai de la recherche (20261227T163743Z)

PostgreSQL: PostgreSQL 16.2 on x86_64-pc-mingw64, compiled by gcc.exe (x86_64-posix-seh-rev2, Built by MinGW-W64 project) 12.2.0, 64-bit  
pgvector: 0.6.2, pool 100, ef_search 100, 30 requêtes par taille. Vecteurs synthétiques.

| Taille | Scan exact p50/p95 (ms) | HNSW p50/p95 (ms) | Rappel HNSW vs exact | Construction HNSW (s) | Filtre Hamming SQL p50/p95 (ms) |
|---|---|---|---|---|---|
| 10,000 | 77.92 / 138.11 | n/a | n/a | n/a | 7.2 / 12.89 |
| 50,000 | 1505.81 / 2811.13 | n/a | n/a | n/a | 56.7 / 66.25 |
| 100,000 | 2658.87 / 4258.23 | n/a | n/a | n/a | 112.4 / 198.75 |
