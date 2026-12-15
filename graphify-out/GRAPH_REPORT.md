# Graph Report - jejakgit  (2026-12-15)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 240 nodes · 469 edges · 15 communities (8 shown, 7 thin omitted)
- Extraction: 99% EXTRACTED · 1% INFERRED · 0% AMBIGUOUS · INFERRED: 5 edges (avg confidence: 0.85)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `8688a0e0`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- git_extractor.py
- connect
- test_agent.py
- storage.py
- app.py
- api
- cli.py
- steps
- TestM1
- jejakgit

## God Nodes (most connected - your core abstractions)
1. `connect()` - 25 edges
2. `index_repo()` - 18 edges
3. `push_db()` - 17 edges
4. `enrich_pending_batch()` - 15 edges
5. `answer_question()` - 14 edges
6. `create_app()` - 13 edges
7. `enrich_pending()` - 13 edges
8. `pull_db()` - 11 edges
9. `TestM1` - 9 edges
10. `main()` - 9 edges

## Surprising Connections (you probably didn't know these)
- `seed()` --calls--> `connect()`  [EXTRACTED]
  tests/test_agent.py → jejakgit/core/db.py
- `seed()` --calls--> `connect()`  [EXTRACTED]
  tests/test_api.py → jejakgit/core/db.py
- `make_db()` --calls--> `connect()`  [EXTRACTED]
  tests/test_storage.py → jejakgit/core/db.py
- `seed()` --calls--> `connect()`  [EXTRACTED]
  tests/test_enricher.py → jejakgit/core/db.py
- `_open()` --calls--> `connect()`  [EXTRACTED]
  jejakgit/cli.py → jejakgit/core/db.py

## Import Cycles
- None detected.

## Communities (15 total, 7 thin omitted)

### Community 0 - "git_extractor.py"
Cohesion: 0.10
Nodes (15): _enrichment_status(), _expand_numstat_path(), _first_parent_chain(), _git(), index_repo(), _load_canonical_map(), _parse_show(), is_docs_path() (+7 more)

### Community 1 - "connect"
Cohesion: 0.11
Nodes (16): connect(), get_meta(), set_meta(), enrich_pending(), enrich_pending_batch(), _fail(), _files_for(), _parse_batch() (+8 more)

### Community 2 - "test_agent.py"
Cohesion: 0.09
Nodes (11): answer_question(), _context(), BM25, commit_detail(), _docs(), file_timeline(), search_commits(), tokens() (+3 more)

### Community 3 - "storage.py"
Cohesion: 0.13
Nodes (14): _multipart(), _post_file(), pull_db(), _push_anon(), push_db(), _push_drive(), _push_gcs(), _push_hf() (+6 more)

### Community 4 - "app.py"
Cohesion: 0.09
Nodes (11): AskRequest, create_app(), ask(), health(), open_db(), regrets(), stats(), timeline() (+3 more)

### Community 5 - "api"
Cohesion: 0.12
Nodes (15): build, environment, image, ports, volumes, JEJAKGIT_API, JEJAKGIT_DB, services (+7 more)

### Community 6 - "cli.py"
Cohesion: 0.17
Nodes (4): main(), _open(), ask(), get()

### Community 7 - "steps"
Cohesion: 0.15
Nodes (12): jobs, test, name, on, pull_request, push, run, uses (+4 more)

## Knowledge Gaps
- **1 isolated node(s):** `jejakgit`
  These have ≤1 connection - possible missing edges. (Counts symbols only; 94 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **7 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `connect()` connect `connect` to `git_extractor.py`, `test_agent.py`, `storage.py`, `app.py`, `cli.py`?**
  _High betweenness centrality (0.159) - this node is a cross-community bridge._
- **What connects `jejakgit` to the rest of the system?**
  _1 weakly-connected nodes found - possible missing edges._
- **Should `git_extractor.py` be split into smaller, more focused modules?**
  _Cohesion score 0.09986504723346828 - nodes in this community are weakly interconnected._
- **Why does `answer_question()` connect `test_agent.py` to `connect`, `app.py`, `cli.py`?**
  _High betweenness centrality (0.070) - this node is a cross-community bridge._
- **Should `connect` be split into smaller, more focused modules?**
  _Cohesion score 0.112375533428165 - nodes in this community are weakly interconnected._
- **Why does `index_repo()` connect `git_extractor.py` to `TestM1`, `connect`, `cli.py`?**
  _High betweenness centrality (0.055) - this node is a cross-community bridge._
- **Should `test_agent.py` be split into smaller, more focused modules?**
  _Cohesion score 0.09309309309309309 - nodes in this community are weakly interconnected._