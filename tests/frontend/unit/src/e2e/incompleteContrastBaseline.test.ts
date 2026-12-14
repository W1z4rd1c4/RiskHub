import { describe, expect, it } from 'vitest';

import { compareIncompleteCounts } from '../../../e2e/helpers/incompleteContrastBaseline';

/**
 * The axe-incomplete contrast baseline ratchet used by theme-contrast-matrix.spec.ts (#184,
 * NEW-V1-02): a raised count and an unrecorded decrease both fail; matching counts pass.
 */
describe('incomplete-contrast baseline ratchet', () => {
  it('fails a raised count and an unrecorded decrease', () => {
    const baseline = { '/controls/:id': 1, '/issues': 0, '/retired': 2 };
    // Seeded raise: an unknown route counts as 0, a known route above its record fails.
    expect(compareIncompleteCounts(baseline, { '/controls/:id': 2, '/issues': 0, '/retired': 2 }).raised)
      .toEqual(['/controls/:id 1 -> 2']);
    expect(compareIncompleteCounts(baseline, { '/new-route': 1, '/controls/:id': 1, '/retired': 2 }).raised)
      .toEqual(['/new-route 0 -> 1']);
    // Seeded unrecorded decreases: a lower count, and a non-zero route the audit no longer visits.
    expect(compareIncompleteCounts(baseline, { '/controls/:id': 0, '/issues': 0, '/retired': 2 }).unrecorded)
      .toEqual(['/controls/:id 1 -> 0']);
    expect(compareIncompleteCounts(baseline, { '/controls/:id': 1, '/issues': 0 }).unrecorded)
      .toEqual(['/retired 2 -> not audited']);
    // Matching counts pass both ways.
    expect(compareIncompleteCounts(baseline, { '/controls/:id': 1, '/issues': 0, '/retired': 2 }))
      .toEqual({ raised: [], unrecorded: [] });
    expect(compareIncompleteCounts({}, { '/': 0 })).toEqual({ raised: [], unrecorded: [] });
  });
});
