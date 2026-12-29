# DataQual

**Can you trust an AI judge?** DataQual checks an automated judge against real human votes and shows where it can label alone, where people are still needed, and how many human labels that takes.

- **Checked against published results.** From the raw MT-Bench votes (3,355 human, 2,400 GPT-4) it reproduces all eight agreement figures in [Zheng et al. (2023)](https://arxiv.org/abs/2306.05685), with identical vote counts.
- **Works on your data.** Upload a CSV of pairwise votes and get the same audit. Nothing is stored.
- **Shows its uncertainty.** Every interval treats votes on the same prompt as related, and small files get a warning instead of a verdict.

[Open the audit](https://kveigas.github.io/dataqual/) · [Methods and limits](docs/JUDGE_AUDIT.md) · [Evidence](docs/evidence/judge-audit/summary.md)

The sections below describe the annotation workspace, which analyses categorical labels.

> **Research-Grade AI Annotation Quality & Review Prioritization System**  
> *Release Candidate `v4.0.0-rc1`*

**Local post-RC1 revalidation:** review ranking now consumes actual Dawid–Skene posteriors, and synthetic recovery evaluation excludes development-gold items. Historical RC1 ranking results are not performance claims for this revision. See [the technical reassessment](docs/TECHNICAL_REASSESSMENT.md) for corrections, reproducible checks, and limitations. These changes were released to the live demo on 1 October 2026.

DataQual is an evidence-backed system for preserving, validating, and analyzing crowdsourced and human-in-the-loop annotation data. It combines an immutable storage foundation, agreement statistics (Krippendorff's Alpha), multi-class Dawid–Skene consensus EM, Bayesian worker reliability, disagreement diagnostics, and review queue prioritization.

## Live Interactive Demo

Try DataQual v4 live in your browser:  
**https://kveigas.github.io/dataqual/**

- **Deterministic Synthetic Demo**: Click **Explore Demo Dataset** to instantly bootstrap and analyze a 100-item, 12-annotator synthetic environment (Scenario S12, seed 42).
- **Genuine Analytics Engine**: All agreement metrics, Dawid–Skene consensus, annotator intelligence profiles, quality flags, and review prioritization queues are computed by the DataQual analysis engine: live by the API service for uploaded datasets and, for the demo dataset, at deploy time.
- **Instant Start**: The API runs on a free tier that sleeps when idle (up to a minute to wake). The demo's responses are therefore pre-computed during the site build by the same code, from the same deterministic dataset, and shipped with the page, so the demo opens immediately; imports and uploaded datasets use the live API.
- **Synthetic Benchmark Research**: Synthetic simulation benchmark metrics (AUREC@20%) compare prioritization strategies under controlled ground truth.
- **Data Isolation**: User-uploaded CSV/JSON datasets remain strictly isolated from demo fixtures.

## Key Capabilities

- **Immutable Evidence Storage**: SHA-256 intake checksums, DuckDB catalog, Parquet snapshot storage.
- **Agreement & Gold Performance**: Raw agreement, Krippendorff's Alpha, macro precision/recall/F1, Brier score, ECE.
- **Consensus Engine**: Majority Vote, development-gold weighted vote, from-scratch reference-compatible Dawid–Skene (100% Crowd-Kit parity).
- **Annotator Intelligence**: Bayesian Beta-Binomial worker reliability and Dirichlet confusion with explicit evidence states (`CREDIBLY_LOW`, `UNCERTAIN`, `NOT_LOW`).
- **Disagreement Diagnostics**: Evidence-backed heuristic quality flags (`probable_quality_defect`, `probable_ambiguity_policy_issue`, `mixed_evidence`).
- **Review Prioritization & Simulation**: Decomposable Expected Review Value ($ERV$), 12 controlled synthetic scenarios (S1–S12), and multi-seed budget evaluation (AUREC@20%).
- **Adaptive Label Collection**: Per-item plan — *settled* (stop labelling), *needs more labels*, or *expert review* for persistent disagreement — from a smoothed Dawid–Skene worker model, with no gold used. Available as an API endpoint and the **Label collection** view.

## Key Research Findings

- **Real Benchmark Parity**: DataQual reference-compatible Dawid–Skene achieves **100% hard-label parity** against the Crowd-Kit reference benchmark on the Requirements Annotation dataset (`0.00000` gold accuracy difference, posterior MAE $\approx 7.72 \times 10^{-11}$).
- **Majority Vote vs Dawid–Skene**: Majority Vote achieved `0.79167` gold accuracy vs `0.77083` for Dawid–Skene on the real benchmark, confirming that EM consensus does not automatically beat simple voting when the co-annotation graph is sparse.
- **Review Efficiency (ERV)**: The fixed heuristic ($raw_i = 0.60 u_i + 0.20 h_i + 0.20 e_i$) remains experimental. The corrected five-seed revalidation does not establish superiority over entropy or worker-reliability baselines. Do not reuse the historical 56.4% claim for the current ranking implementation.
- **Adaptive Label Collection (synthetic)**: across S1–S12 (5 seeds), stopping at 95% confidence matched full-redundancy accuracy in every scenario while using 0–14% fewer labels at the registered 3–5 labels per item; in an exploratory 7–9 labels-per-item design it used 25–63% fewer labels within 0.8 accuracy points. See `docs/evidence/adaptive-collection*/` and the reassessment addendum (including a discarded overconfident first version).

## Quick Start & Local Execution

### Requirements
- Python 3.12 (`uv` package manager)
- Node.js 24 (`pnpm`)

### Setup & One-Click Demo
```powershell
uv sync --all-groups --locked
pnpm install --frozen-lockfile
uv run python scripts/run_demo.py
```

### Launch Interactive Application
```powershell
# Terminal 1: Backend API
uv run dataqual serve

# Terminal 2: Frontend UI
pnpm --dir frontend dev
```
Open `http://127.0.0.1:5173`. Vite proxies `/api` requests to `http://127.0.0.1:8000`.

## Documentation Suite

- [RESEARCH_SUMMARY.md](docs/RESEARCH_SUMMARY.md): Executive summary of research questions, methods, and practical implications.
- [ARCHITECTURE_SUMMARY.md](docs/ARCHITECTURE_SUMMARY.md): System architecture, data flow, and ground-truth isolation boundaries.
- [METHODS_MATRIX.md](docs/METHODS_MATRIX.md): Detailed matrix of all 20+ implemented statistical methods.
- [RELEASE_BENCHMARK_SUMMARY.md](docs/RELEASE_BENCHMARK_SUMMARY.md): Complete real-dataset and synthetic scenario benchmark results.
- [RC1_SCIENTIFIC_FREEZE.md](docs/RC1_SCIENTIFIC_FREEZE.md): Scientific core freeze registry and configuration hashes.
- [RC1_PROVENANCE_AUDIT.md](docs/RC1_PROVENANCE_AUDIT.md): End-to-end evidence chain audit.
- [DEPENDENCY_AND_DATA_LICENSES.md](docs/DEPENDENCY_AND_DATA_LICENSES.md): Dependency and benchmark dataset attribution.

## Honest Research Limitations

- **Model-Estimated Scores**: Dawid–Skene posteriors and ERV scores are heuristic indicators, not calibrated probabilities or monetary ROI.
- **Scope Exclusion**: Drift, BOCPD, GLAD, MACE, EBCC, active learning, AI-assist, fairness/subgroup analysis, weak supervision, and model training are explicitly excluded.

## License

DataQual's original source code is licensed under the Apache License 2.0. Third-party dependencies and benchmark datasets remain subject to their respective licenses; see [docs/DEPENDENCY_AND_DATA_LICENSES.md](docs/DEPENDENCY_AND_DATA_LICENSES.md).

