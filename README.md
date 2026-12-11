# JejakGit

**Arkeolog kode: telusuri jejak commit, ungkap alasan di balik arsitektur.**

JejakGit mengindeks riwayat Git sebuah repositori menjadi satu file SQLite portabel, memperkaya setiap commit menjadi catatan arsitektur terstruktur, lalu menjawab pertanyaan historis dengan sitasi commit hash yang terverifikasi.

> Status: **pre-development**. Konsep dan PRD selesai; pipeline sedang dibangun.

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
| F-04 | Regret Detector (commit besar → hotfix <48 jam) | P1 |
| F-05 | Auto-ADR (Context / Decision / Consequences) | P1 |
| F-06 | Timeline evolusi interaktif | P2 |

### Guardrail

Hash yang boleh dikutip terbatas pada hash yang dikembalikan tool pada turn itu — bukan sekadar "ada di database". Validator deterministik menolak sisanya.

## Stack

- Python 3.11+, PyDriller, SQLite (`sqlite3` stdlib), NumPy
- Gemini Flash-Lite untuk enrichment, Gemini Flash untuk Q&A
- Embedding lokal `BAAI/bge-m3`
- FastAPI + Streamlit
- Jalan lokal dan di Google Colab, biaya nol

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
