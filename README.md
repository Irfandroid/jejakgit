# JejakGit

**Arkeolog kode: telusuri jejak commit, ungkap alasan di balik arsitektur.**

JejakGit mengindeks riwayat Git sebuah repositori menjadi satu file SQLite portabel, memperkaya setiap commit menjadi catatan arsitektur terstruktur, lalu menjawab pertanyaan historis dengan sitasi commit hash yang terverifikasi.

> Status: **M1 selesai** — ekstraksi Git, skema DB, noise filter, DAG/first-parent, rename tracking, watermark, Regret Detector. **M2 enrichment** (provenance: `enrich_model`, `enrich_prompt_version` per commit) dan **M3 RAG Q&A + validator sitasi** sudah jalan dalam bentuk satu putaran (BM25 → LLM → guardrail), plus co-change query. **Multi-user Tahap A** (dari PRD v1.0): workspace, repository, API key, scope retrieval per repo + snapshot SHA di jawaban; belum OAuth GitHub, belum PostgreSQL/pgvector. Belum: ADR, metrik evaluasi (P@k, faithfulness, precision/recall regret).

## Masalah

Git mencatat *apa* yang berubah dan *kapan*, tapi tidak pernah menjelaskan *kenapa*. Dokumentasi usang, commit message seperti `fix bug`, dan regresi tanpa jejak asal membuat engineer baru menghabiskan berjam-jam menebak.

## Konsep

Riwayat repo diperlakukan seperti situs arkeologi:

- **Lapisan** — commit, tersusun kronologis
- **Artefak** — diff, apa yang berubah
- **Nomor katalog** — commit hash, bukti yang tidak bisa dikarang
- **Jejak kerusakan** — hotfix yang menyusul dalam 48 jam

```
repo ──► EKSKAVASI (offline, sekali) ──► jejakgit.db ──► RUANG PAMER (online, tiap tanya)
         extract → filter → regret → enrich            router → tools → sintesis → validator
```

## Fitur

| Kode | Fitur | Prioritas |
|---|---|---|
| F-01 | Git ingestion (noise filter, DAG, rename, incremental) | P0 |
| F-02 | Semantic enrichment (intent, komponen, tradeoff, risk) | P0 |
| F-03 | Temporal Q&A dengan sitasi hash terverifikasi | P0 |
| F-04 | Kandidat Regret (commit besar → hotfix <48 jam; heuristik SZZ-like) | P1 |
| F-05 | Auto-ADR (Context / Decision / Consequences) | P1 |
| F-06 | Timeline evolusi interaktif | P2 |

### Guardrail

Hash yang boleh dikutip terbatas pada hash yang dikembalikan tool pada turn itu — bukan sekadar "ada di database". Validator deterministik menolak sisanya.

Guardrail ini menjamin **hash valid**, bukan **klaim benar**. Faithfulness belum diukur.

**Kandidat regret, bukan deteksi.** Regret Detector adalah heuristik terinspirasi SZZ (file-level, tanpa `git blame`, jendela 48 jam, threshold `MIN_TRIGGER_LINES=50`, `MIN_TRIGGER_FILES=3`), bukan implementasi SZZ dan bukan classifier terlatih. Sajikan sebagai kandidat dengan alasan tersimpan di kolom `reason`.

### Multi-user (Tahap A)

Tabel: `users`, `workspaces`, `workspace_members`, `repositories`, `repository_access`, `api_keys`. Setiap commit punya `repository_id`; API key (header `X-API-Key`, disimpan sebagai SHA-256) di-resolve ke user → daftar repo yang boleh diakses → semua query retrieval/stats/regrets/timeline/cochange difilter sebelum scoring. Empty scope = nol hasil (deny by default). `/ask` menerima `repository_id` (opsional bila user hanya punya satu repo) dan mengembalikan `snapshot: {repository_id, ref, commit_sha}`; `repository_id` di luar akses → 403.

```bash
# buat owner + workspace + repo + API key; commit tanpa repository_id ditautkan ke repo ini
jejakgit access setup --db jejakgit.db --workspace "Demo" --owner-email owner@x \
  --repo-name psf/requests --repo-url https://github.com/psf/requests --ref main
# tambah anggota + akses repo tertentu + API key
jejakgit access invite --db jejakgit.db --workspace-id ws_... --email dev@x --role developer \
  --repo repo_...
```

Batas: role belum membedakan hak tulis (baru owner vs anggota + grant repo); belum ada endpoint create workspace/invite via HTTP, OAuth GitHub, atau conversation history; `jejakgit index` belum menerima `--repo-id` (commit baru ber-`repository_id` NULL tidak terlihat oleh retrieval sampai ditautkan).

## Stack

- Python 3.11+ stdlib + git CLI, SQLite (`sqlite3` stdlib) — tanpa dependensi runtime (M1)
- LLM: Gemini (butuh key) atau Pollinations (gratis, tanpa key) untuk enrichment; endpoint sama untuk Q&A
- Tanpa embedding. Retrieval BM25 murni (`jejakgit/agent/retrieval.py`); hybrid RRF belum dipakai
- FastAPI + Streamlit
- Jalan lokal dan di Google Colab, biaya nol

## Cara Jalan

### Google Colab (disarankan untuk demo)

Buka `notebooks/jejakgit_colab.ipynb` di Colab → Runtime → Run all.
Notebook meng-clone repo ini + repo target demo (default `psf/requests`, 300 commit terakhir),
mengindeks ke `jejakgit.db`, menampilkan statistik dan regret, lalu menyimpan DB sesuai `DB_BACKEND`
(`download`, `drive`, `file`, `catbox`, `litterbox`, `s3`, `gs`, `hf`).
Ulangi kapan saja: indexing inkremental, commit yang sudah ada dilewati.

> Catatan: notebook meng-clone JejakGit dari GitHub (`JEJAKGIT_URL` di sel konfigurasi) — push dulu perubahan terbaru agar versi ter-clone yang terbaru.

### Lokal

```bash
pip install -e .            # opsional; tanpa ini pun bisa dari root repo
jejakgit index <path-repo> --db jejakgit.db --max-commits 300
jejakgit enrich --db jejakgit.db --provider pollinations --batch 3
jejakgit ask "kenapa Content-Length UTF-8 diperbaiki?" --db jejakgit.db
jejakgit stats --db jejakgit.db
jejakgit regrets --db jejakgit.db
```

Tanpa dependensi runtime di luar Python 3.11+ dan `git` CLI (ekstraksi nilai `git show -M`, bukan PyDriller, agar tidak ada C-extension saat deploy).

### Perkaya commit (M2)

```bash
# gratis tanpa key, ~45 detik per batch 3 commit (limit 100 balasan/hari per IP)
jejakgit enrich --db jejakgit.db --provider pollinations --batch 3

# Gemini (butuh key; kualitas lebih konsisten, kuota gratis per hari)
export GEMINI_API_KEY=...
jejakgit enrich --db jejakgit.db --limit 40
```

Status per commit: `pending` → `enriched` / `failed`; aman diulang. Prompt memuat diff 3.000 karakter dan hanya file non-noise. Endpoint Pollinations menerima data commit (repo publik) ke pihak ketiga — jangan pakai untuk repo privat; gunakan Gemini/Ollama untuk itu.

Catatan: endpoint gratis `text.pollinations.ai` bisa 400 (alias model dicabut). Karena itu `/ask` punya fallback **ekstraktif**: bila LLM gagal, jawaban disusun dari ringkasan commit hasil retrieval, tetap dengan sitasi hash. Field `degraded` di response menandai kondisi ini.

### Deploy (API + UI)

```bash
docker build -t jejakgit:demo .
docker compose up -d --no-build
# API  : http://localhost:8000/docs  (butuh header X-API-Key)
# UI   : http://localhost:8501
# health: curl http://localhost:8000/health
```

`docker compose up --build` bisa gagal di sebagian mesin Windows (`resolve: The system cannot find the path specified`); dua perintah di atas setara. UI membaca API key dari `.env` di root repo (`JEJAKGIT_API_KEY=...`, di-gitignore) atau diisi di sidebar. Compose memakai `jejakgit-work/jejakgit.db` sebagai volume read-only. Untuk DB lain:
`JEJAKGIT_DB=/path/jejakgit.db` saat menjalankan API langsung.

Endpoint API: `/health` (publik), sisanya wajib `X-API-Key`: `/stats`, `/regrets`, `/timeline`, `/cochange?path=<file>`, `/ask` (POST, opsional `repository_id`).

Demo publik sementara tanpa akun: `cloudflared tunnel --url http://127.0.0.1:8501` (UI) atau `:8000` (API). URL berganti tiap restart.

Deploy publik permanen belum dilakukan — butuh akun host. Pilihan yang cocok untuk stack ini:

| Host | Cara | Butuh |
|---|---|---|
| Render | Web Service dari Dockerfile, disk untuk DB | akun + repo GitHub |
| Fly.io | `fly launch` dari Dockerfile, volume `/data` | akun + kartu |
| VPS | `docker compose up -d` | server + SSH |
| Hugging Face Spaces | Docker Space | akun HF + token |

### Memindahkan `jejakgit.db`

Runtime Colab hilang saat disconnect. Pilih penyimpanan sesuai kebutuhan:

| Target | Perintah | Butuh | Catatan |
|---|---|---|---|
| Unduh | (sel notebook) | — | paling simpel |
| Google Drive | `jejakgit push drive:jejakgit/jejakgit.db` | akun Google, Colab | persisten, makan kuota Drive |
| Berkas lokal | `jejakgit push file:/path/jejakgit.db` | — | hanya selama sesi |
| Catbox | `jejakgit push catbox --public` | — | publik, permanen, ≤200 MB |
| Litterbox | `jejakgit push litterbox --public` | — | publik, 72 jam, ≤1 GB |
| S3 / R2 / MinIO | `jejakgit push s3://bucket/key` | `boto3` + kredensial | privasi terkontrol |
| Google Cloud Storage | `jejakgit push gs://bucket/key` | `google-cloud-storage` | login akun Google |
| Hugging Face | `jejakgit push hf://user/dataset/db/jejakgit.db` | `HF_TOKEN` | dataset publik |

`jejakgit pull <url|file:path> --db jejakgit.db` mengunduh lalu **memverifikasi** DB (`PRAGMA quick_check`, jumlah commit/regret, SHA-256) sebelum dipakai.

`catbox`/`litterbox` adalah host publik: pesan commit, nama, dan email author ikut terbaca siapa pun. Karena itu wajib `--public`; untuk repo privat pakai `s3`/`hf` privat atau `drive`. Keduanya juga menolak IP datacenter, jadi **unggah dari Colab ke catbox/litterbox akan gagal** — dari Colab pakai `drive`/`s3`/`gs`/`hf` atau unduh langsung; `pull` tetap bisa mengambil URL catbox dari dalam Colab.

Tes: `python -m unittest discover -s tests -v` (repo sintetis, tanpa jaringan).

## Struktur (rencana)

```
jejakgit/
├── jejakgit/
│   ├── core/          # config, database, skema
│   ├── ingestion/     # git_extractor, regret_engine, enricher
│   ├── agent/         # tools, reasoning, validator
│   └── api/           # routes FastAPI
├── ui/                # dashboard Streamlit
├── scripts/           # eval_benchmark, demo
├── tests/
└── docs/              # PRD
```

## Roadmap

| Milestone | Isi |
|---|---|
| M1 | Extractor + skema DB + noise filter + watermark |
| M2 | Regret engine + enrichment |
| M3 | Tools + `/ask` + validator sitasi |
| M4 | ADR + timeline |
| M5 | Evaluasi, packaging, demo |

## Lisensi

MIT — lihat [LICENSE](LICENSE).
