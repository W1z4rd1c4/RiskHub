import { afterAll, describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import type { SafeTFunction } from '@/i18n/hooks';
import { getRoleLabel, roleFilterOptions } from '@/lib/roleLabels';

const t = ((key: string, options?: Record<string, unknown>) => i18n.t(key, { defaultValue: key, ...options })) as SafeTFunction;

/** Audit GAP-D-06: role codes render as translated role names, never raw codes. */
describe('getRoleLabel', () => {
    afterAll(async () => {
        await i18n.changeLanguage('en');
    });

    it.each([
        ['en', 'risk_manager', 'Risk Manager'],
        ['en', 'department_head', 'Department Head'],
        ['cs', 'risk_manager', 'Risk manažer'],
        ['cs', 'employee', 'Zaměstnanec'],
    ] as const)('translates seeded roles (%s %s)', async (language, role, expected) => {
        await i18n.changeLanguage(language);
        expect(getRoleLabel(role, t)).toBe(expected);
    });

    it('humanizes custom role codes and tolerates empty input', () => {
        expect(getRoleLabel('it_ops-lead', t)).toBe('It ops lead');
        expect(getRoleLabel(null, t)).toBe('');
    });
});

/** #187: the owner role filter of the Risk and Control forms offers "All" plus one option per role. */
describe('roleFilterOptions', () => {
    afterAll(async () => {
        await i18n.changeLanguage('en');
    });

    it('leads with an "All" option whose value clears the filter, then each role by its translated name', async () => {
        await i18n.changeLanguage('en');
        expect(roleFilterOptions(['risk_manager', 'it_ops'], t)).toEqual([
            { value: '', label: 'All' },
            { value: 'risk_manager', label: 'Risk Manager' },
            { value: 'it_ops', label: 'It ops' },
        ]);
    });

    it('localizes the option labels and keeps the role codes as values', async () => {
        await i18n.changeLanguage('cs');
        expect(roleFilterOptions(['employee'], t)).toEqual([
            { value: '', label: 'Vše' },
            { value: 'employee', label: 'Zaměstnanec' },
        ]);
    });
});
