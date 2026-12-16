import { describe, expect, it } from 'vitest';
import { recordReportDestination, reportOrigin } from '@/pages/shared/useRecordBack';

describe('report drilldown state', () => {
    it.each(['risks', 'vendors', 'assets', 'processes'])('restores a data quality result from %s', (type) => {
        const query = 'status=findings&check=DQ-20&dq_offset=50';
        const origin = reportOrigin('quality', new URLSearchParams(query));
        expect(recordReportDestination(`/${type}/4`, origin)?.to).toBe(`/ict-register/data-quality?${query}`);
    });

    it('only carries supported filters and never trusts a destination path from history', () => {
        const origin = { report: 'history', query: 'page=4&result=warning&return_to=elsewhere&page=5', path: '//outside.example/' };
        expect(recordReportDestination('/controls/10', origin)?.to).toBe('/audit-trail?page=4&result=warning');
        expect(recordReportDestination('/controls/10/edit', origin)).toBeNull();
        expect(recordReportDestination('/assets/10', origin)).toBeNull();
        expect(recordReportDestination('/controls/10', { ...origin, report: 'other' })).toBeNull();
        expect(recordReportDestination('/controls/10', null)).toBeNull();
    });
});
