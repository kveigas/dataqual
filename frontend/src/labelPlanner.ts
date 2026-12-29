const Z = 1.96;

export interface Spread {
  human_variance: number;
  judge_variance: number;
  covariance: number;
}

/** Half-width of the 95% interval when n human labels are combined with N judge-only verdicts. */
export function halfWidth(spread: Spread, humanLabels: number, judgeOnly: number): number {
  const reduction =
    judgeOnly > 0 && spread.judge_variance > 0 && spread.covariance > 0
      ? spread.covariance ** 2 / (spread.judge_variance * (1 + humanLabels / judgeOnly))
      : 0;
  return Z * Math.sqrt(Math.max(0, spread.human_variance - reduction) / humanLabels);
}

/** Fewest human labels that reach the target margin of error, or null above ten million. */
export function humanLabelsNeeded(spread: Spread, target: number, judgeOnly: number): number | null {
  let high = 2;
  while (halfWidth(spread, high, judgeOnly) > target) {
    high *= 2;
    if (high > 10_000_000) return null;
  }
  let low = 2;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (halfWidth(spread, middle, judgeOnly) <= target) high = middle;
    else low = middle + 1;
  }
  return high;
}
