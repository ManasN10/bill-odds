// Score formatting for the scorecard: the reports' own precision (Brier and log loss 4 decimals,
// AUC and ECE 3), a true minus sign, and intervals in brackets. Formatting only, no arithmetic.
import type { Checkpoint } from "@/lib/contract";

export const CHECKPOINT_LABEL: Record<Checkpoint, string> = {
  at_filing: "At filing",
  launch: "Day before the session",
  crossover_eve: "Eve of crossover",
  adjournment_eve: "Eve of adjournment",
};

export const CHECKPOINT_TEXT: Record<Checkpoint, string> = {
  at_filing: "each bill's first forecast",
  launch: "the day before the session opens",
  crossover_eve: "the morning of crossover day, with data through the day before",
  adjournment_eve: "the morning of the last scheduled day, with data through the day before",
};

export const MODEL_LABEL: Record<string, string> = {
  staged: "This model",
  B3: "Baseline 3: stage and politics",
  B2: "Baseline 2: stage only",
  B1: "Baseline 1: overall rate",
  direct_lr: "One-step logistic model",
};

export function fixed(n: number, digits: number): string {
  return n.toFixed(digits).replace(/^-/, "\u2212");
}

// A gap or change that can go either way: always signed, so "+1.5" never reads as a level.
export function signed(n: number, digits: number): string {
  const s = fixed(n, digits);
  return n > 0 && s !== fixed(0, digits) ? `+${s}` : s;
}

export function interval(lo: number, hi: number, digits: number): string {
  return `[${fixed(lo, digits)}, ${fixed(hi, digits)}]`;
}

export function pct1(p: number): string {
  return `${(p * 100).toFixed(1)}%`;
}
