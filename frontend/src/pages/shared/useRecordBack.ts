import { useLocation, useNavigate } from 'react-router-dom';
import { useTranslation } from '@/i18n/hooks';

/** Report drilldowns carry the source filters in router state, keeping detail links portable. */
export function reportOrigin(report: 'history' | 'quality', search: URLSearchParams) {
    return { report, query: search.toString() };
}

export function recordReportDestination(pathname: string, state: unknown) {
    if (!state || typeof state !== 'object' || !('report' in state)
        || !('query' in state) || typeof state.query !== 'string') return null;
    // Never use a path supplied in history state. Only the two supported reports
    // and their own query keys may override the ordinary register Back action.
    const history = state.report === 'history' && /^\/controls\/[1-9]\d*$/.test(pathname);
    const quality = state.report === 'quality' && /^\/(risks|processes|assets|vendors)\/[1-9]\d*$/.test(pathname);
    if (!history && !quality) return null;
    const params = new URLSearchParams(state.query);
    const allowed = history ? ['result', 'page'] : ['check', 'status', 'dq_offset'];
    const query = new URLSearchParams();
    for (const [key, value] of params) {
        if (allowed.includes(key) && !query.has(key)) query.set(key, value);
    }
    const route = history ? '/audit-trail' : '/ict-register/data-quality';
    return { to: query.size ? `${route}?${query}` : route, history };
}

export function useRecordBack(register: string, registerLabel: string) {
    const location = useLocation();
    const navigate = useNavigate();
    const { t } = useTranslation('common');
    // Only same-tab relationship links set this marker. Returning one history
    // entry also restores the originating record's filters and report context.
    const state: unknown = location.state;
    const from = state && typeof state === 'object' && 'relatedFrom' in state ? state.relatedFrom : null;
    if (/^\/(assets|processes|vendors)\/[1-9]\d*$/.test(location.pathname)
        && (from === 'assets' || from === 'processes' || from === 'vendors')) {
        const label = from === 'assets' ? t('actions.back_to_asset')
            : from === 'processes' ? t('actions.back_to_process') : t('actions.back_to_vendor');
        return { label, onClick: () => void navigate(-1) };
    }
    const report = recordReportDestination(location.pathname, location.state);
    return {
        label: !report ? registerLabel : report.history ? t('actions.back_to_executions') : t('actions.back_to_quality'),
        onClick: () => void navigate(report?.to ?? register),
    };
}
