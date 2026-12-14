/**
 * Ratchet comparison for the axe-incomplete colour-contrast baseline
 * (`theme-contrast-incomplete-baseline.json`, NEW-V1-02, #184).
 *
 * The recorded count per route may only go down, and a decrease must be
 * recorded: a run whose count is below the baseline fails until the baseline is
 * rewritten with `UPDATE_CONTRAST_BASELINE=1`, so an improvement cannot silently
 * leave headroom for a later regression. A route the baseline lists with a
 * non-zero count that the audit no longer visits is stale and fails the same way.
 */
export interface IncompleteBaselineComparison {
  /** Routes whose unresolved count rose above the baseline (an unknown route counts as 0). */
  raised: string[];
  /** Routes whose count fell below the baseline, or baseline routes no longer audited. */
  unrecorded: string[];
}

export function compareIncompleteCounts(
  baseline: Readonly<Record<string, number>>,
  counts: Readonly<Record<string, number>>,
): IncompleteBaselineComparison {
  const raised: string[] = [];
  const unrecorded: string[] = [];
  for (const [route, count] of Object.entries(counts)) {
    const recorded = baseline[route] ?? 0;
    if (count > recorded) raised.push(`${route} ${recorded} -> ${count}`);
    else if (count < recorded) unrecorded.push(`${route} ${recorded} -> ${count}`);
  }
  for (const [route, recorded] of Object.entries(baseline)) {
    if (!(route in counts) && recorded > 0) unrecorded.push(`${route} ${recorded} -> not audited`);
  }
  return { raised: raised.sort(), unrecorded: unrecorded.sort() };
}
