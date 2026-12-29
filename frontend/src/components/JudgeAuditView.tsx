import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";

import { api, Estimate, JudgeAudit } from "../api";
import { humanLabelsNeeded } from "../labelPlanner";

/** Votes handed over by OpsPilot's Rater Studio, which is served from the same site. */
export const HANDOFF_KEY = "preference-votes-handoff";

const pct = (value: number, digits = 0) => `${(value * 100).toFixed(digits)}%`;
const points = (value: number) => `${value >= 0 ? "+" : "−"}${Math.abs(value * 100).toFixed(1)}`;
const count = (value: number) => value.toLocaleString("en-US");
const range = (estimate: Estimate) =>
  estimate.lower === null || estimate.upper === null
    ? "interval needs more prompts"
    : `95% interval ${pct(estimate.lower)} to ${pct(estimate.upper)}`;
const capital = (text: string) => (text === "stem" ? "STEM" : text.charAt(0).toUpperCase() + text.slice(1));

const DECISION = {
  judge_comparable: { label: "Judge can label", icon: "✓" },
  keep_humans: { label: "Keep people", icon: "!" },
  collect_more: { label: "Collect more votes", icon: "…" },
} as const;

/** Fewer rated comparisons than this cannot support a plan. */
const MIN_FOR_PLAN = 30;

type Series = "people" | "judge" | "combined";

function Legend({ items }: { items: [Series, string][] }) {
  return (
    <ul className="legend">
      {items.map(([series, label]) => <li key={series}><i className={`dot ${series}`} />{label}</li>)}
    </ul>
  );
}

/** Dots with 95% intervals on a shared 0–100% scale. The same table row always prints the numbers. */
function IntervalPlot({ rows }: { rows: [Series, string, Estimate][] }) {
  return (
    <div className="interval-plot" style={{ height: `${rows.length * 18}px` }} aria-hidden="true">
      {rows.map(([series, name, estimate], index) => (
        <div
          key={series} className="interval-row" style={{ top: `${index * 18}px` }}
          title={`${name}: ${pct(estimate.value, 1)}, ${range(estimate)}`}
        >
          {estimate.lower !== null && estimate.upper !== null && (
            <span
              className={`whisker ${series}`}
              style={{ left: pct(estimate.lower, 2), width: pct(estimate.upper - estimate.lower, 2) }}
            />
          )}
          <span className={`dot ${series}`} style={{ left: pct(estimate.value, 2) }} />
        </div>
      ))}
    </div>
  );
}

const Scale = () => <span className="scale"><span>0%</span><span>50%</span><span>100%</span></span>;

function headline(audit: JudgeAudit): { title: string; detail: string } {
  const { judge_human: judge, human_human: people, difference } = audit.agreement;
  if (!people || !difference || difference.lower === null || difference.upper === null) {
    return {
      title: `${audit.judge} matches a person’s choice ${pct(judge.value)} of the time.`,
      detail:
        "There is no human baseline yet, so this number cannot say whether that is good. Ask a second person to vote on the same comparisons.",
    };
  }
  const numbers =
    `The judge and a person pick the same answer ${pct(judge.value)} of the time. Two people do so ${pct(people.value)} of the time.`;
  if (difference.upper < 0) {
    return { title: `${audit.judge} agrees with people less than people agree with each other.`, detail: numbers };
  }
  if (difference.lower > -0.1) {
    const weak = audit.categories.filter((row) => row.recommendation === "keep_humans").map((row) => row.category);
    const exception = weak.length ? ` The exception is ${weak.join(", ")}, where people should keep labelling.` : "";
    return { title: `${audit.judge} is about as reliable as a second person, on average.`, detail: numbers + exception };
  }
  return { title: `There are too few votes to say whether ${audit.judge} can stand in for people.`, detail: numbers };
}

function Findings({ audit }: { audit: JudgeAudit }) {
  const self = audit.rankings.find((row) => audit.judge.toLowerCase().startsWith(row.model.toLowerCase()));
  const cards: [string, string, string][] = [];
  if (audit.position) {
    cards.push([
      "Changes its mind when the order is swapped",
      pct(audit.position.inconsistent.value),
      `On these comparisons it matches people only ${pct(audit.position.agreement_inconsistent.value)} of the time, against ${pct(audit.position.agreement_consistent.value)} on the rest.`,
    ]);
  }
  if (audit.length) {
    cards.push([
      "Prefers the longer answer",
      pct(audit.length.judge_prefers_longer.value),
      `People choose the longer answer ${pct(audit.length.human_prefers_longer.value)} of the time on the same comparisons, a gap of ${points(audit.length.difference.value)} points.`,
    ]);
  }
  if (self) {
    cards.push([
      "Its scores for its own answers, against people’s",
      `${points(self.judge_minus_human.value)} pts`,
      "This fits self-preference but does not prove it: the judge could also be noticing something people miss.",
    ]);
  }
  if (audit.replacement) {
    const passed = audit.replacement.results.find((row) => row.passed);
    cards.push([
      "Replacement test",
      !passed ? "Not passed" : passed.epsilon === 0 ? "Passed" : `Needs ${pct(passed.epsilon)} slack`,
      passed && passed.epsilon > 0
        ? `Compared with ${audit.replacement.raters} people one by one, the judge passes only when it is allowed to be ${pct(passed.epsilon)} worse in return for being cheaper.`
        : `Compared one by one with ${audit.replacement.raters} people who each rated at least 30 shared items.`,
    ]);
  }
  if (!cards.length) return null;
  return (
    <div className="findings">
      {cards.map(([label, value, detail]) => (
        <article key={label} className="finding"><h3>{label}</h3><strong>{value}</strong><p>{detail}</p></article>
      ))}
    </div>
  );
}

function CategoryTable({ audit }: { audit: JudgeAudit }) {
  if (!audit.categories.length) return null;
  return (
    <section className="card" aria-labelledby="category-title">
      <h2 id="category-title">Where can the judge label alone?</h2>
      <p>
        How often two people agree is the yardstick. Where people often disagree with each other, a judge cannot be
        expected to agree with them much more.
      </p>
      <Legend items={[["judge", "AI judge and a person agree"], ["people", "Two people agree"]]} />
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Agreement by category">
        <table className="audit-table">
          <thead>
            <tr>
              <th scope="col">Category</th><th scope="col" className="plot-column"><Scale /></th>
              <th scope="col">Judge</th><th scope="col">People</th><th scope="col">Gap (95% interval)</th><th scope="col">Decision</th>
            </tr>
          </thead>
          <tbody>
            {audit.categories.map((row) => {
              const { judge_human: judge, human_human: people, difference } = row.agreement;
              const decision = DECISION[row.recommendation];
              const plot: [Series, string, Estimate][] = [["judge", "AI judge and a person", judge]];
              if (people) plot.push(["people", "Two people", people]);
              return (
                <tr key={row.category}>
                  <th scope="row">{capital(row.category)}</th>
                  <td><IntervalPlot rows={plot} /></td>
                  <td>{pct(judge.value)}</td>
                  <td>{people ? pct(people.value) : "—"}</td>
                  <td>
                    {difference ? points(difference.value) : "—"}
                    {difference && difference.lower !== null && difference.upper !== null && (
                      <small> ({points(difference.lower)} to {points(difference.upper)})</small>
                    )}
                  </td>
                  <td>
                    <span className={`verdict ${row.recommendation}`}><i aria-hidden="true">{decision.icon}</i>{decision.label}</span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="fine-print">
        <b>Judge can label:</b> we are 95% confident the judge is less than 10 points behind. <b>Keep people:</b> the
        judge is worse, after correcting for testing several categories. Everything else needs more votes.
      </p>
    </section>
  );
}

function Leaderboard({ audit }: { audit: JudgeAudit }) {
  if (!audit.rankings.length) return null;
  return (
    <section className="card" aria-labelledby="ranking-title">
      <h2 id="ranking-title">Does the judge change the scores?</h2>
      <p>
        Win rate per model, with a tie counting as half. The combined estimate uses the judge to sharpen the human
        result and corrects the judge’s bias, so it still measures what people think.
      </p>
      <Legend items={[["people", "People only"], ["judge", "AI judge only"], ["combined", "Combined"]]} />
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Model win rates">
        <table className="audit-table">
          <thead>
            <tr>
              <th scope="col">Model</th><th scope="col" className="plot-column"><Scale /></th>
              <th scope="col">People</th><th scope="col">Judge</th><th scope="col">Combined</th><th scope="col">Judge bias</th>
            </tr>
          </thead>
          <tbody>
            {audit.rankings.map((row) => {
              const bias = row.judge_minus_human;
              const clear = bias.lower !== null && bias.upper !== null && (bias.lower > 0 || bias.upper < 0);
              return (
                <tr key={row.model}>
                  <th scope="row">{row.model}</th>
                  <td>
                    <IntervalPlot
                      rows={[["people", "People only", row.human], ["judge", "AI judge only", row.judge], ["combined", "Combined", row.combined]]}
                    />
                  </td>
                  <td>{pct(row.human.value)}</td><td>{pct(row.judge.value)}</td><td>{pct(row.combined.value)}</td>
                  <td>{points(bias.value)} pts{!clear && <small> (not clear)</small>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Planner({ audit }: { audit: JudgeAudit }) {
  const rankings = audit.rankings.filter((entry) => entry.human.n >= MIN_FOR_PLAN);
  const [model, setModel] = useState(rankings[0].model);
  const [margin, setMargin] = useState(5);
  const [judgeOnly, setJudgeOnly] = useState(5000);
  const row = rankings.find((entry) => entry.model === model) ?? rankings[0];
  const alone = humanLabelsNeeded(row, margin / 100, 0);
  const combined = humanLabelsNeeded(row, margin / 100, judgeOnly);
  const share = alone && combined ? combined / alone : 1;
  return (
    <section className="card" aria-labelledby="planner-title">
      <h2 id="planner-title">How many human labels do you need?</h2>
      <p>
        Choose how precise the win rate must be. The judge’s cheap verdicts replace part of the human work, but only as
        far as they track human opinion.
      </p>
      <div className="planner">
        <div className="planner-controls">
          <label>
            Model to measure
            <select value={row.model} onChange={(event) => setModel(event.target.value)}>
              {rankings.map((entry) => <option key={entry.model}>{entry.model}</option>)}
            </select>
          </label>
          <label>
            Margin of error: ±{margin} points
            <input type="range" min={2} max={10} value={margin} onChange={(event) => setMargin(Number(event.target.value))} />
          </label>
          <label>
            Judge-only comparisons: {count(judgeOnly)}
            <input type="range" min={0} max={20000} step={500} value={judgeOnly} onChange={(event) => setJudgeOnly(Number(event.target.value))} />
          </label>
        </div>
        <div className="planner-result" aria-live="polite">
          <div><span>People only</span><b>{alone ? count(alone) : "—"}</b><i className="bar people" style={{ width: "100%" }} /></div>
          <div><span>People plus judge</span><b>{combined ? count(combined) : "—"}</b><i className="bar combined" style={{ width: pct(share, 1) }} /></div>
          <p><strong>{pct(1 - share)} fewer human labels</strong> for the same precision.</p>
        </div>
      </div>
      <p className="fine-print">
        Assumes each comparison uses a different prompt. Several comparisons on one prompt carry less information, so
        plan for more.
      </p>
    </section>
  );
}

function Routing({ routing }: { routing: NonNullable<JudgeAudit["routing"]> }) {
  const [share, setShare] = useState(routing.planned_share);
  const values = routing.curve.flatMap((entry) => [entry.routed, entry.random]);
  const low = Math.floor(Math.min(...values) * 50) / 50;
  const high = Math.max(low + 0.02, Math.ceil(Math.max(...values) * 50) / 50);
  const x = (value: number) => 44 + value * 540;
  const y = (value: number) => 190 - ((value - low) / (high - low)) * 165;
  const path = (key: "routed" | "random") =>
    routing.curve.map((entry, index) => `${index ? "L" : "M"}${x(entry.human_share).toFixed(1)},${y(entry[key]).toFixed(1)}`).join("");
  const point = routing.curve.reduce((best, entry) =>
    Math.abs(entry.human_share - share) < Math.abs(best.human_share - share) ? entry : best);
  const gain = routing.gain_over_judge;
  return (
    <section className="card" aria-labelledby="routing-title">
      <h2 id="routing-title">Which comparisons should go to people?</h2>
      <p>
        Send people the cases where the judge is usually wrong, such as verdicts that flip when the order is swapped.
        Let the judge decide the rest. The rule is tested on prompts it has not seen, against a person who did not
        make the decision.
      </p>
      <Legend items={[["combined", "Send the riskiest cases"], ["people", "Send cases at random"]]} />
      <div className="routing-chart">
        <svg
          viewBox="0 0 600 225" role="img"
          aria-label={`Agreement with a person goes from ${pct(routing.judge_only, 1)} with the judge alone to ${pct(point.routed, 1)} when ${pct(point.human_share)} of comparisons go to people.`}
        >
          {[low, (low + high) / 2, high].map((tick) => (
            <g key={tick}>
              <line x1={44} x2={584} y1={y(tick)} y2={y(tick)} className="grid" />
              <text x={38} y={y(tick) + 4} textAnchor="end">{pct(tick)}</text>
            </g>
          ))}
          {[0, 0.25, 0.5, 0.75, 1].map((tick) => <text key={tick} x={x(tick)} y={212} textAnchor="middle">{pct(tick)}</text>)}
          <path d={path("random")} className="line people" />
          <path d={path("routed")} className="line combined" />
          <line x1={x(point.human_share)} x2={x(point.human_share)} y1={20} y2={190} className="cursor" />
          <circle cx={x(point.human_share)} cy={y(point.random)} r={5} className="point people" />
          <circle cx={x(point.human_share)} cy={y(point.routed)} r={5} className="point combined" />
        </svg>
        <label>
          Share sent to people: {pct(point.human_share)}
          <input type="range" min={0} max={1} step={0.05} value={share} onChange={(event) => setShare(Number(event.target.value))} />
        </label>
        <p aria-live="polite">
          <strong>{pct(point.routed, 1)}</strong> agreement with a person, against {pct(point.random, 1)} when the same
          number is chosen at random.
        </p>
      </div>
      {gain.lower !== null && gain.upper !== null && (
        <p className="fine-print">
          The axis does not start at zero. At {pct(routing.planned_share)}, the gain over the judge alone is {points(gain.value)} points
          (95% interval {points(gain.lower)} to {points(gain.upper)}). Read the rest of the curve as exploratory.
        </p>
      )}
    </section>
  );
}

interface UploadProps {
  ready: boolean;
  active: boolean;
  pending: boolean;
  error: string | null;
  onFiles: (files: File[]) => void;
  onRun: () => void;
  onBack: () => void;
}

/** Problems with the file are explained by the server; a server problem needs plain words here. */
function explain(error: Error): string {
  return error instanceof TypeError || error.message.startsWith("Request failed")
    ? "The server did not answer. It may still be starting, so try again in a minute."
    : error.message;
}

/** Several raters' files become one. The server skips the repeated header rows. */
function joined(files: File[]): File | null {
  if (files.length < 2) return files[0] ?? null;
  return new File(files.flatMap((file) => [file, "\n"]), `${files.length} files`, { type: "text/csv" });
}

function Upload({ ready, active, pending, error, onFiles, onRun, onBack }: UploadProps) {
  const id = useId();
  return (
    <section className="card upload" id="audit-yours" aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>Audit your own judge</h2>
      <p>Upload one row per vote. The file is analysed in memory and is not stored. Leave out names and other personal data. To combine several raters, choose all of their files together.</p>
      <div className="upload-row">
        <label>
          Votes (CSV)
          <input
            type="file" accept=".csv,text/csv" multiple
            onChange={(event) => onFiles([...(event.target.files ?? [])])}
          />
        </label>
        <button type="button" disabled={!ready || pending} onClick={onRun}>
          {pending ? "Auditing…" : "Run the audit"}
        </button>
        {active && (
          <button type="button" className="quiet-button" onClick={onBack}>Back to the example</button>
        )}
      </div>
      {pending && <p role="status">Analysing. If the server was asleep, starting it can take up to a minute.</p>}
      {error && <p role="alert" className="error">{error}</p>}
      <details>
        <summary>File format and an example</summary>
        <p>
          Required columns: <code>item_id</code>, <code>model_a</code>, <code>model_b</code>, <code>rater_id</code>,{" "}
          <code>rater_type</code> (<code>human</code> or <code>judge</code>) and <code>verdict</code> (<code>a</code>,{" "}
          <code>b</code>, <code>tie</code> or <code>inconsistent</code>). Optional columns: <code>cluster_id</code> (the
          prompt), <code>category</code>, <code>length_a</code> and <code>length_b</code>.
        </p>
        <p>Run your judge twice with the answers swapped. If its choice changes, record one verdict of <code>inconsistent</code>.</p>
        <p><a href={`${import.meta.env.BASE_URL}demo-snapshot/mt-bench-votes.csv`} download>Download the MT-Bench votes as an example</a></p>
      </details>
    </section>
  );
}

export function JudgeAuditView() {
  const reference = useQuery({ queryKey: ["judge-audit-reference"], queryFn: api.judgeAuditReference, staleTime: Infinity });
  const [file, setFile] = useState<File | null>(null);
  const [handedOver, setHandedOver] = useState(false);
  const [own, setOwn] = useState<{ audit: JudgeAudit; file: File } | null>(null);
  const upload = useMutation({
    mutationFn: (input: { file: File; judge?: string }) => api.judgeAudit(input.file, input.judge),
    onSuccess: (audit, input) => {
      setOwn({ audit, file: input.file });
      if (!input.judge) window.scrollTo({ top: 0, behavior: "smooth" });
    },
  });
  const run = upload.mutate;
  useEffect(() => {
    let votes: string | null = null;
    try {
      votes = window.localStorage.getItem(HANDOFF_KEY);
      if (votes) window.localStorage.removeItem(HANDOFF_KEY);
    } catch {
      // Storage can be blocked; the visitor can still upload the file.
    }
    if (votes) {
      const handed = new File([votes], "rater-studio-votes.csv", { type: "text/csv" });
      setFile(handed);
      setHandedOver(true);
      run({ file: handed });
    }
  }, [run]);
  const audit = own?.audit ?? reference.data;
  const verdict = audit && headline(audit);
  const failure = upload.isError ? explain(upload.error) : null;
  // Votes that arrive from the Rater Studio are reported at the top, where that visitor is looking.
  const arriving = handedOver && own === null;
  return (
    <>
      <section className="intro">
        <div className="eyebrow">AI judge audit</div>
        <h1>Can you trust an AI judge?</h1>
        <p>
          Teams use AI models to grade other models because human ratings are slow and expensive. DataQual checks an AI
          judge against real human votes, then shows where it can take over and where people are still needed.
        </p>
        <div className="intro-actions">
          <button type="button" onClick={() => document.getElementById("audit-yours")?.scrollIntoView({ behavior: "smooth" })}>Audit your own judge</button>
          <a className="button quiet-button" href="#view=overview">Open the annotation workspace</a>
        </div>
      </section>
      {arriving && upload.isPending && (
        <p role="status" className="card arriving"><strong>Checking your votes from the Rater Studio…</strong> If the server was asleep, starting it can take up to a minute. An example is shown below until then.</p>
      )}
      {arriving && failure && (
        <div role="alert" className="card arriving">
          <p><strong>Your votes could not be checked.</strong> {failure}</p>
          <button type="button" onClick={() => file && run({ file })}>Try again</button>
        </div>
      )}
      {reference.isPending && !own && <p role="status">Loading the audit…</p>}
      {reference.isError && !own && (
        <p role="alert" className="error">
          The example audit could not be loaded.{" "}
          <button type="button" className="quiet-button" onClick={() => reference.refetch()}>Try again</button>
        </p>
      )}
      {audit && verdict && (
        <div className="audit">
          <section className="card headline" aria-labelledby="verdict-title">
            <p className="source">{own ? `Your file: ${own.file.name}` : "Example: GPT-4 as the judge on MT-Bench, a public dataset from 2023"}</p>
            <h2 id="verdict-title">{verdict.title}</h2>
            <p>{verdict.detail}</p>
            <dl className="counts">
              <div><dt>Human votes</dt><dd>{count(audit.human_votes)}</dd></div>
              <div><dt>People</dt><dd>{count(audit.human_raters)}</dd></div>
              <div><dt>Judge verdicts</dt><dd>{count(audit.items_judged)}</dd></div>
              <div><dt>Prompts</dt><dd>{count(audit.prompts)}</dd></div>
            </dl>
            {own && own.audit.judges.length > 1 && (
              <label className="judge-choice">
                Judge to audit
                <select value={own.audit.judge} disabled={upload.isPending} onChange={(event) => run({ file: own.file, judge: event.target.value })}>
                  {own.audit.judges.map((name) => <option key={name}>{name}</option>)}
                </select>
              </label>
            )}
            {own && audit.warnings.map((warning) => <p className="warning" key={warning}>{warning}</p>)}
          </section>
          <Findings audit={audit} />
          <CategoryTable audit={audit} />
          <Leaderboard audit={audit} />
          <div className="card-pair">
            {audit.rankings.some((entry) => entry.human.n >= MIN_FOR_PLAN) && <Planner key={`${own?.file.name ?? "example"}-${audit.judge}`} audit={audit} />}
            {audit.routing && <Routing routing={audit.routing} />}
          </div>
        </div>
      )}
      <Upload
        ready={file !== null} active={own !== null} pending={upload.isPending && !arriving} error={arriving ? null : failure}
        onFiles={(next) => { setFile(joined(next)); setHandedOver(false); upload.reset(); }}
        onRun={() => file && run({ file })}
        onBack={() => { setOwn(null); upload.reset(); window.scrollTo({ top: 0, behavior: "smooth" }); }}
      />
      <section className="card" aria-labelledby="methods-title">
        <h2 id="methods-title">How it works, and what it cannot tell you</h2>
        <div className="methods">
          <ul>
            <li>
              The code reproduces all eight agreement figures published for this dataset by{" "}
              <a href="https://arxiv.org/abs/2306.05685">Zheng et al. (2023)</a>, with the same vote counts.
            </li>
            <li>Intervals are calculated per prompt, because votes on the same prompt are not independent.</li>
            <li>
              The combined estimate uses{" "}
              <a href="https://arxiv.org/abs/2311.01453">prediction-powered inference (Angelopoulos et al., 2023)</a>. In
              resampling tests on these votes, its 95% intervals held the true value 94% to 96% of the time.
            </li>
            <li>The replacement test is the <a href="https://arxiv.org/abs/2501.10970">alternative annotator test (Calderon et al., 2025)</a>.</li>
          </ul>
          <ul>
            <li>The example uses models and a judge from 2023. Its numbers do not carry over to newer judges, but the method does.</li>
            <li>Each category in the example has only ten prompts, so its intervals are wide.</li>
            <li>Agreeing with people is not the same as being correct, especially in maths and coding.</li>
            <li>
              Data: <a href="https://huggingface.co/datasets/lmsys/mt_bench_human_judgments">MT-Bench human judgments</a>,
              CC BY 4.0. DataQual stores the votes and answer lengths, not the conversations.
            </li>
          </ul>
        </div>
      </section>
    </>
  );
}
