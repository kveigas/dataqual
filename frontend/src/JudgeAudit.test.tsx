import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import { App } from "./App";
import { JudgeAudit } from "./api";
import { HANDOFF_KEY } from "./components/JudgeAuditView";
import { halfWidth, humanLabelsNeeded } from "./labelPlanner";

const estimate = (value: number, lower: number | null = value - 0.03, upper: number | null = value + 0.03) =>
  ({ value, lower, upper, n: 100, clusters: 40 });
const agreement = (judge: number, people: number) =>
  ({ judge_human: estimate(judge), human_human: estimate(people), difference: estimate(judge - people) });

const audit: JudgeAudit = {
  audit_version: "1", judge: "GPT-4", judges: ["GPT-4"], votes: 5755, human_votes: 3355, human_raters: 65,
  items_judged: 2400, items_compared: 1814, prompts: 80,
  agreement: agreement(0.66, 0.65), agreement_without_ties: agreement(0.85, 0.82),
  categories: [
    { category: "coding", agreement: agreement(0.6, 0.69), inconsistent_rate: 0.2, adjusted_p: 0.03, recommendation: "keep_humans" },
    { category: "stem", agreement: agreement(0.72, 0.67), inconsistent_rate: 0.1, adjusted_p: 1, recommendation: "judge_comparable" },
  ],
  position: { inconsistent: estimate(0.16), agreement_consistent: estimate(0.72), agreement_inconsistent: estimate(0.38) },
  length: { judge_prefers_longer: estimate(0.75), human_prefers_longer: estimate(0.7), difference: estimate(0.05) },
  replacement: { raters: 8, advantage_probability: 0.85, results: [{ epsilon: 0, winning_rate: 0, passed: false }, { epsilon: 0.2, winning_rate: 0.5, passed: true }] },
  rankings: [{
    model: "gpt-4", human: estimate(0.73), judge: estimate(0.86), combined: estimate(0.74), judge_minus_human: estimate(0.12),
    judge_weight: 0.2, label_saving: 0.1, human_variance: 0.12, judge_variance: 0.12, covariance: 0.06, judged_items: 800,
  }],
  routing: {
    items: 960, judge_only: 0.67, human_only: 0.671, planned_share: 0.2, gain_over_judge: estimate(0.03, 0.01, 0.05),
    curve: [0, 0.2, 1].map((share) => ({ human_share: share, routed: share === 0.2 ? 0.7 : 0.67, random: 0.67 })),
  },
  warnings: [],
};
const own: JudgeAudit = {
  ...audit, judge: "rule-1", judges: ["rule-1", "rule-2"], categories: [], position: null, length: null, replacement: null,
  rankings: [], routing: null, warnings: ["Only 3 independent prompts."],
  agreement: { judge_human: estimate(0.5, null, null), human_human: null, difference: null },
};

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><App /></QueryClientProvider>);
}

beforeEach(() => {
  window.location.hash = "";
  window.localStorage.clear();
  window.scrollTo = vi.fn() as typeof window.scrollTo;
});

test("opens on the judge audit and states the result in plain words", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(audit)));
  renderApp();
  expect(screen.getByRole("heading", { level: 1, name: "Can you trust an AI judge?" })).toBeVisible();
  expect(await screen.findByRole("heading", { name: "GPT-4 is about as reliable as a second person, on average." })).toBeVisible();
  expect(screen.getByText(/exception is coding, where people should keep labelling/)).toBeVisible();
  expect(screen.getByRole("row", { name: /Coding.*Keep people/ })).toBeVisible();
  expect(screen.getByRole("row", { name: /STEM.*Judge can label/ })).toBeVisible();
  expect(screen.getByText("+12.0 pts", { selector: "strong" })).toBeVisible();
  expect(screen.getByText("Needs 20% slack")).toBeVisible();
});

test("planner and routing respond to their controls", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(audit)));
  renderApp();
  const judgeOnly = await screen.findByLabelText(/Judge-only comparisons/);
  expect(screen.queryByText("0% fewer human labels")).toBeNull();
  fireEvent.change(judgeOnly, { target: { value: "0" } });
  expect(screen.getByText("0% fewer human labels")).toBeVisible();
  fireEvent.change(screen.getByLabelText(/Share sent to people/), { target: { value: "1" } });
  expect(screen.getByLabelText(/Share sent to people: 100%/)).toBeVisible();
});

test("reports votes from the Rater Studio at the top and can retry them", async () => {
  window.localStorage.setItem("preference-votes-handoff", "item_id\n1");
  let broken = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
    if (init?.method === "POST" && broken) throw new TypeError("Failed to fetch");
    return new Response(JSON.stringify(audit));
  });
  renderApp();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Your votes could not be checked. The server did not answer.");
  expect(window.localStorage.getItem("preference-votes-handoff")).toBeNull();
  broken = false;
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("Your file: rater-studio-votes.csv")).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("does not plan from a handful of votes", async () => {
  const few = { ...audit, rankings: [{ ...audit.rankings[0], human: { ...estimate(0.5), n: 10 } }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(few)));
  renderApp();
  expect(await screen.findByRole("heading", { name: "Does the judge change the scores?" })).toBeVisible();
  expect(screen.queryByRole("heading", { name: "How many human labels do you need?" })).toBeNull();
});

test("audits an uploaded file, explains gaps, switches judge and returns to the example", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) =>
    new Response(JSON.stringify(init?.method === "POST" ? own : audit)));
  renderApp();
  await screen.findByText(/a public dataset from 2023/);
  fireEvent.change(screen.getByLabelText("Votes (CSV)"), { target: { files: [new File(["x"], "mine.csv")] } });
  fireEvent.click(screen.getByRole("button", { name: "Run the audit" }));
  expect(await screen.findByText("Your file: mine.csv")).toBeVisible();
  expect(screen.getByRole("heading", { name: "rule-1 matches a person’s choice 50% of the time." })).toBeVisible();
  expect(screen.getByText("Only 3 independent prompts.")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Judge to audit"), { target: { value: "rule-2" } });
  await waitFor(() => expect((fetch.mock.lastCall?.[1]?.body as FormData).get("judge")).toBe("rule-2"));
  fireEvent.click(await screen.findByRole("button", { name: "Back to the example" }));
  expect(screen.getByText(/a public dataset from 2023/)).toBeVisible();
});

test("picks up votes handed over by the Rater Studio once", async () => {
  window.localStorage.setItem(HANDOFF_KEY, "item_id\n1");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) =>
    new Response(JSON.stringify(init?.method === "POST" ? own : audit)));
  renderApp();
  expect(await screen.findByText("Your file: rater-studio-votes.csv")).toBeVisible();
  expect(window.localStorage.getItem(HANDOFF_KEY)).toBeNull();
});

test("shows why a file was rejected", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) =>
    init?.method === "POST"
      ? new Response(JSON.stringify({ error: { message: "Missing column(s): verdict." } }), { status: 422 })
      : new Response(JSON.stringify(audit)));
  renderApp();
  fireEvent.change(screen.getByLabelText("Votes (CSV)"), { target: { files: [new File(["x"], "bad.csv")] } });
  fireEvent.click(screen.getByRole("button", { name: "Run the audit" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Missing column(s): verdict.");
});

test("navigation switches between the audit and the workspace", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    new Response(JSON.stringify(String(url).includes("judge-audit") ? audit : [])));
  renderApp();
  expect(screen.getByRole("link", { name: "AI judge audit" })).toHaveAttribute("aria-current", "page");
  window.location.hash = "#view=overview";
  expect(await screen.findByRole("heading", { name: "Evidence before quality claims." })).toBeVisible();
  window.location.hash = "#judge";
  expect(await screen.findByRole("heading", { name: "Can you trust an AI judge?" })).toBeVisible();
});

test("label planner finds the smallest sufficient sample", () => {
  const spread = { human_variance: 0.12, judge_variance: 0.12, covariance: 0.06 };
  const alone = humanLabelsNeeded(spread, 0.05, 0)!;
  expect(alone).toBe(Math.ceil((1.96 ** 2 * 0.12) / 0.05 ** 2));
  const combined = humanLabelsNeeded(spread, 0.05, 5000)!;
  expect(combined).toBeLessThan(alone);
  expect(halfWidth(spread, combined, 5000)).toBeLessThanOrEqual(0.05);
  expect(halfWidth(spread, combined - 1, 5000)).toBeGreaterThan(0.05);
  expect(humanLabelsNeeded(spread, 1e-6, 0)).toBeNull();
  // A judge that is unrelated to people saves nothing.
  expect(humanLabelsNeeded({ ...spread, covariance: 0 }, 0.05, 5000)).toBe(alone);
});
