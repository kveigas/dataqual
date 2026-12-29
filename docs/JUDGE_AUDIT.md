# AI judge audit

Teams use a language model to grade other models because human ratings are slow and expensive. The
audit answers four questions before that is trusted:

1. Does the judge agree with people as often as people agree with each other?
2. Where does it fail (category, answer order, answer length, its own answers)?
3. How many human labels are still needed for a given precision?
4. Which comparisons should go to a person?

## Input

One CSV row per vote, up to 50,000 rows and the API's upload limit. Uploads are analysed in memory
and never stored.

| Column | Required | Meaning |
| --- | --- | --- |
| `item_id` | yes | One comparison. Every vote on it must use the same A/B order. |
| `model_a`, `model_b` | yes | What produced each answer. |
| `rater_id` | yes | Person or judge. Use pseudonyms. |
| `rater_type` | yes | `human` or `judge`. |
| `verdict` | yes | `a`, `b`, `tie`, or (judge only) `inconsistent`. |
| `cluster_id` | no | The prompt. Defaults to `item_id`. |
| `category` | no | Used for the per-category decision. |
| `length_a`, `length_b` | no | Answer lengths, for the length check. |

`inconsistent` means the judge chose a different answer when A and B were swapped. It counts as a
tie, as in Zheng et al.

Files from several raters can be joined, or chosen together on the page. Repeated header rows and
identical repeated judge verdicts are skipped; conflicting ones are rejected.

API: `GET /api/v1/judge-audit/reference`, `GET /api/v1/judge-audit/reference/votes.csv`,
`POST /api/v1/judge-audit` (multipart `file`, optional `judge`).

## Methods

| Part | Method |
| --- | --- |
| Agreement | Share of judge-human vote pairs, and of human-human vote pairs, that match. |
| Intervals | Linearised ratio estimator with prompts as clusters, small-sample correction, Student t with (prompts − 1) degrees of freedom. |
| Few votes | Each agreement interval also covers a version with one imaginary vote added each way (after Agresti and Caffo, 2000), so a few unanimous votes do not read as certainty. In simulations with 5 to 60 prompts, a judge that was 11 to 12 points worse was called *Judge can label* in at most about 5% of runs. |
| Judge minus people | Difference of the two rates, paired by prompt. |
| Category decision | *Keep people* if the judge is worse at 5% after Holm correction. *Judge can label* if the lower limit of the difference is above −10 points. Otherwise *collect more votes*. |
| Length | How often the longer answer is chosen, for judge and people, on the same non-tied votes. |
| Replacement test | Alternative annotator test: each person is compared with the judge on items with at least two other raters; one-sided t-tests, Benjamini–Yekutieli at 5%, passed when the judge wins against at least half. Reported at ε = 0, 0.10, 0.15 and 0.20. |
| Win rates | Mean score per model (win 1, tie 0.5, loss 0). *Combined* is power-tuned prediction-powered inference with cluster-robust variance; the weight on the judge falls to zero if it does not help. |
| Label planner | The same variance formula solved for the number of human labels, assuming one comparison per prompt. Shown only for models with at least 30 human-rated comparisons. |
| Routing | The judge's reliability per category and verdict type is learned on four fifths of the prompts and used to rank the rest. Results are scored against a second person who did not make the decision. |

## Reference result

GPT-4 (pairwise) on MT-Bench: 3,355 human votes from 65 people, 2,400 judge verdicts, 80 prompts.

- The eight agreement figures in Table 5 of Zheng et al. are reproduced from the raw votes, with
  identical vote counts. See [the evidence](evidence/judge-audit/summary.md).
- Judge-human agreement is 66.2%; human-human agreement is 65.5%.
- Coding is the only category where the judge is worse after correction (−8.2 points).
- 15.8% of verdicts change when the answers are swapped. People agree with those 38% of the time,
  against 72% for the rest.
- GPT-4 rates its own answers 11.9 points higher than people do.
- The replacement test passes only at ε = 0.20.

## Limits

- The models and the judge are from 2023. The numbers do not describe current judges.
- Each category has ten prompts. "Judge can label" is a statement about these prompts and a
  10-point margin, not a guarantee.
- The planned routing share (20%) has an interval; the rest of the curve does not and is
  exploratory.
- Agreement with people is not correctness.
- The alternative annotator test excludes people with fewer than 30 shared items, which leaves 8 of
  65 raters here.
- Category names follow the published order of the MT-Bench questions (ten per category).

## Rebuilding

```powershell
uv run python scripts/build_mt_bench_votes.py --human human.parquet --judge gpt4_pair.parquet
uv run python scripts/evaluate_judge_audit.py --output docs/evidence/judge-audit
```

The parquet files are not in this repository. The build script checks their SHA-256 and keeps only
verdicts, model names, question ids and word counts.

## References

- Zheng et al. (2023). *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena.*
  [arXiv:2306.05685](https://arxiv.org/abs/2306.05685). Data:
  [lmsys/mt_bench_human_judgments](https://huggingface.co/datasets/lmsys/mt_bench_human_judgments),
  CC BY 4.0.
- Calderon, Reichart and Dror (2025). *The Alternative Annotator Test for LLM-as-a-Judge.*
  [arXiv:2501.10970](https://arxiv.org/abs/2501.10970).
- Agresti and Caffo (2000). *Simple and Effective Confidence Intervals for Proportions and
  Differences of Proportions Result from Adding Two Successes and Two Failures.* The American
  Statistician 54(4).
- Angelopoulos, Duchi and Zrnic (2023). *PPI++: Efficient Prediction-Powered Inference.*
  [arXiv:2311.01453](https://arxiv.org/abs/2311.01453).
