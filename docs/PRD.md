# PRD — JejakGit

**Time-Travel Codebase & Architecture Archaeologist**

| | |
|---|---|
| Versi | 0.1 (draft) |
| Tanggal | 2026-12-11 |
| Status | Menunggu persetujuan |
| Pemilik | — |

---

## 1. Ringkasan

JejakGit mengindeks riwayat Git sebuah repositori menjadi satu file SQLite portabel, memperkaya tiap commit dengan ringkasan arsitektur terstruktur, lalu menjawab pertanyaan historis/kausal dengan sitasi commit hash yang terverifikasi. Diferensiator: **Regret Detector** (commit besar yang diikuti perbaikan dalam <48 jam) dan **Auto-ADR**.

Tagline: *Arkeolog kode: telusuri jejak commit, ungkap alasan di balik arsitektur.*

## 2. Masalah

- Dokumentasi arsitektur usang; alasan historis hanya hidup di kepala maintainer.
- Pesan commit pendek (`fix bug`, `wip`) tidak menjelaskan dampak arsitektural.
- Engineer baru dan reviewer sulit melacak asal regresi.
- Alat LLM atas kode umumnya menjawab tanpa bukti yang bisa diaudit.

## 3. Pengguna

| Persona | Kebutuhan utama |
|---|---|
| Engineer baru | "Kenapa bagian ini begini?" dengan bukti commit |
| Tech lead / reviewer | Titik risiko historis, hotfix berulang |
| Maintainer OSS | ADR otomatis dari riwayat |
| Juri/evaluator | Demo cepat, bukti sitasi nyata, arsitektur jelas |

## 4. Tujuan, Non-Tujuan, Anti-Tujuan

**Tujuan**
1. Ingest repo lokal/URL menjadi `jejakgit.db` dalam satu perintah.
2. Jawaban Q&A selalu bersitasi hash yang valid dan relevan.
3. Regret Detector presisi cukup untuk demo tanpa banjir false positive.
4. ADR dapat dihasilkan dari rentang commit/topik.
5. Jalan di Google Colab (CPU atau T4) dan lokal.

**Non-tujuan (MVP)**
- Bukan code review otomatis, bukan generator kode.
- Bukan analisis multi-repo / monorepo federation.
- Bukan real-time git hook; indexing bersifat batch.
- Bukan UI kolaboratif atau multi-user.

**Anti-tujuan (gagal walau teknis jalan)**
- Jawaban yang mengutip hash nyata tapi tidak mendukung klaim.
- Regret Detector yang menandai mayoritas commit (precision < 50%).
- Indexing 2k commit yang butuh berhari-hari atau biaya tak terduga.
- Demo yang bergantung pada koneksi live ke Colab.

## 5. Metrik Keberhasilan (demo)

| Metrik | Target |
|---|---|
| Hash invalid lolos ke pengguna | 0 |
| Sampel 20 jawaban: minimal 1 sitasi benar-benar mendukung | >=90% |
| Presisi Regret Detector pada 30 kasus berlabel manual | >=70% |
| False positive regret pada commit docs/lock/generated | 0 |
| Latensi /ask p95 | <5 s (1 putaran tool + 1 sintesis) |
| Waktu index 2k commit (Flash-Lite, 8 concurrency) | <20 menit |
| Ukuran `jejakgit.db` per 2k commit | <50 MB |
| Skema enrichment valid sekali jalan | >=98% |

## 6. Lingkup Fitur

| Kode | Fitur | Prioritas | Ringkasan |
|---|---|---|---|
| F-01 | Git Ingestion | P0 | Ekstrak commit + file + diff, filter noise |
| F-02 | Semantic Enrichment | P0 | LLM jadi intent, summary, komponen, tradeoff, risk |
| F-03 | Temporal Q&A + Sitasi | P0 | Tanya-jawab berbasis bukti |
| F-04 | Regret Detector | P1 | Hotfix <48 jam pada file yang sama |
| F-05 | Auto-ADR | P1 | Context / Decision / Consequences |
| F-06 | Timeline Interaktif | P2 | Grafik frekuensi + titik hotfix |

### F-01 — Git Ingestion (P0)

- Sumber: path lokal; URL clone ke temp (opsional).
- Ekstraksi per commit: hash, parent(s), author, timestamp, message, file yang berubah + change type + line counts + diff terpotong.
- **Noise filter wajib**: lockfile (`package-lock.json`, `poetry.lock`, `*.lock`), binary, minified (`*.min.js`), generated (`dist/`, `build/`, `*.pb.go`), vendor, docs-only.
- **DAG handling**: simpan parent di tabel `commit_parents`; walk topologis. Regret dan analisis memakai *first-parent chain* branch target agar tidak salah urut lintas cabang.
- **Rename tracking**: gunakan deteksi rename Git (`-M`)/PyDriller; simpan identitas file kanonik agar lineage tidak putus.
- **Incremental**: watermark `(last_indexed_at, last_indexed_hash)` di tabel meta; upsert idempoten per commit, aman untuk Colab yang putus.
- **Prefilter enrichment**: skip commit merge, <5 baris berubah, dan docs/lock/generated — commit tetap tersimpan, hanya tidak di-LLM-kan.

**Penerimaan**: repo 300-2000 commit terindeks; hitung ulang tidak menduplikasi baris; commit rename terhubung ke path asal.

### F-02 — Semantic Enrichment (P0)

- Output Pydantic `CommitArchaeologyRecord`: `intent_category` (feature/refactor/bugfix/hotfix/config/docs), `architectural_summary`, `impacted_components[]`, `potential_tradeoffs`, `risk_score` 1-5.
- Structured output provider (JSON schema), retry maksimal 2 dengan repair prompt, simpan commit yang gagal sebagai `enrichment_status='failed'` — jangan blokir pipeline.
- Diff dipotong cerdas: buang hunk boilerplate, pertahankan hunk header + N baris awal per file, batas 3000 karakter.
- Batch async, concurrency 4-8, backoff pada 429.

**Penerimaan**: >=98% valid first pass; biaya <=US$2 per 2k commit dengan Flash-Lite; commit gagal terlihat di laporan.

### F-03 — Temporal Q&A + Sitasi (P0)

- Router intent ke tool: `semantic_commit_search`, `trace_file_timeline`, `get_commit_diff_chain`.
- **Guardrail sitasi**: himpunan hash yang boleh dikutip = hash yang dikembalikan tool pada turn itu. Validator deterministik menolak/menandai hash di luar himpunan itu, bukan sekadar "ada di DB".
- Jawaban wajib memuat `[hash7]` + tanggal untuk klaim teknis.
- Streaming opsional; target p95 <5 s.

**Penerimaan**: 0 hash invalid lolos; uji injeksi hash palsu ke prompt tetap tertolak; jawaban tanpa bukti ditandai "tidak ditemukan".

### F-04 — Regret Detector (P1)

Deterministik, tanpa token LLM. Aturan final:

1. Kandidat pemicu `C_j` harus **substansial**: >=50 baris berubah **atau** >=3 file, dan bukan docs/lock/generated, dan bukan merge.
2. `C_i` (fix) memuat keyword `fix|hotfix|revert|patch|bug` **dan** menyentuh file kanonik yang sama dengan `C_j`.
3. `0 < t(C_i) - t(C_j) <= 48 jam`, dalam first-parent chain yang sama.
4. Rename diikuti lewat identitas file kanonik.
5. Eksklusi pesan `fix typo|lint|format|test` bila diff hanya menyentuh test/docs.

**Penerimaan**: presisi >=70% pada 30 kasus berlabel; 0 false positive pada commit docs/lock; output menyertakan alasan (file, jarak waktu, ukuran diff).

### F-05 — Auto-ADR (P1)

- Input: rentang commit (`A..B`), hash tunggal, atau topik.
- Output: Context, Decision, Consequences, Alternatives (jika ada bukti), Status.
- Minimal 2 sitasi valid; tanpa bukti ditolak dengan pesan jelas.
- Simpan sebagai Markdown di `adr/` atau unduh dari UI.

**Penerimaan**: lulus checklist manual pada 5 topik uji; setiap klaim keputusan punya sitasi.

### F-06 — Timeline (P2)

- Plotly: frekuensi commit per minggu, overlay titik hotfix/regret, klik untuk panel detail commit.
- Render <1 s untuk 2k commit; tidak memanggil LLM.

## 7. Alur Pengguna

1. `jejakgit index <repo>` menghasilkan progress, ringkasan (commit, file, regret, biaya estimasi).
2. `jejakgit ask "kenapa auth dirombak?"` menghasilkan jawaban + sitasi.
3. `jejakgit adr --range A..B` menghasilkan Markdown.
4. UI Streamlit: chat, timeline, viewer ADR.

## 8. Kebutuhan Non-Fungsional

- **Portabilitas**: satu file `jejakgit.db`; salin DB sama dengan demo offline tanpa cold start.
- **Privasi**: mode Ollama lokal (`qwen3:8b`) untuk repo sensitif; embedding selalu lokal.
- **Efisiensi token**: <=3000 karakter diff/commit, prefilter sebelum LLM, prompt caching bila tersedia.
- **Ketahanan**: resume idempoten setelah Colab disconnect; watermark per commit.
- **Reproducibility**: simpan `embedding_model` + dimensi + prompt version di tabel meta; ganti model berarti reindex vektor.
- **Observability**: log biaya token, jumlah 429, jumlah commit gagal.

## 9. Keputusan Teknis yang Mengikat

| Keputusan | Alasan |
|---|---|
| SQLite + vektor BLOB lokal (numpy cosine) | hindari C-extension saat deploy; dataset demo kecil |
| Tabel `commit_parents` + first-parent analysis | Git adalah DAG; timestamp bukan urutan topologis |
| Sitasi subset hasil retrieval | mencegah sitasi nyata-tapi-tak-relevan |
| Gerbang ukuran pada regret | hindari false positive massal |
| Rename tracking | lineage file tidak putus |
| Prefilter + watermark | biaya & waktu indexing terkendali |

## 10. Model & Kuota (per Des 2026)

| Peran | Model | Kuota/catatan |
|---|---|---|
| Enrichment | Gemini Flash-Lite (3.1/3.5) | 15 RPM, 250K TPM, 500 RPD gratis; ~$0.25/M input |
| Q&A | Gemini Flash | 5 RPM, 20 RPD gratis; cache jawaban demo |
| Embedding | `BAAI/bge-m3` lokal | tanpa kuota; fallback `multilingual-e5-small` |
| Privasi | Ollama `qwen3:8b` di T4 | 20-30 tok/s; 3-6 jam/2k commit |
| Groq | **tidak dipakai** | free tier turun ke 100 RPD mulai 14 Des 2026 |

Tanpa billing: prefilter wajib memangkas ke <=500 commit ter-enrich per hari.

## 11. Risiko

| Risiko | Dampak | Mitigasi |
|---|---|---|
| Kuota gratis habis di tengah indexing | demo gagal | prefilter, cache, resume, estimasi biaya sebelum jalan |
| Regret precision rendah | diferensiator melemah | gerbang ukuran + validasi 30 kasus manual |
| Repo target terlalu kecil | regret kosong | pilih repo dengan sejarah hotfix nyata |
| Colab disconnect | indexing terputus | watermark + upsert idempoten |
| Jawaban LLM dangkal | juri kecewa | retrieval multi-tool + validator + fallback "tidak ditemukan" |

## 12. Milestone

| # | Isi | Output |
|---|---|---|
| M1 | `git_extractor.py`, skema DB, noise filter, DAG, watermark | index tanpa LLM |
| M2 | `regret_engine.py` + `enricher.py` | DB ter-enrich + regret |
| M3 | tools + reasoning + validator | /ask bersitasi |
| M4 | ADR + timeline | fitur P1/P2 |
| M5 | `eval_benchmark.py`, packaging, demo script | skor + demo siap |

## 13. Pertanyaan Terbuka

1. **Repo target demo**: kandidat dan kedalaman riwayat? (menentukan volume dan apakah DAG penuh perlu)
2. **Billing**: gratis murni (<=500 enrich/hari) atau ada kartu (jalur cepat)?
3. Lingkungan demo akhir: laptop lokal atau Colab?
