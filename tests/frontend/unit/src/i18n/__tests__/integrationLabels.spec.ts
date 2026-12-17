import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { getIntegrationRestrictionLabel } from '@/components/access/permissionPresentation';
import i18n from '@/i18n';
import { resources } from '@/i18n/allResources';
import { toSafeT } from '@/i18n/hooks';

const catalog = readFileSync(resolve('../backend/app/integrations/mcp/operations.csv'), 'utf8');
const operations = catalog.trim().split(/\r?\n/).slice(1).flatMap((line) => {
    const [module, action, , , mode] = line.split(',');
    return ['read', 'change', 'export'].includes(mode) ? [{ module, action }] : [];
});

describe('linked access controls', () => {
    it.each(['en', 'cs'] as const)('names each selectable module and operation unambiguously in %s', async (locale) => {
        await i18n.loadLanguages(locale);
        const t = toSafeT(i18n.getFixedT(locale, 'settings'));
        const { review, permission_resources: permissions } = resources[locale].settings;
        const names: Record<string, string> = { ...permissions, ...review.modules };
        const operationsByName: Record<string, string> = review.labels;
        const labels = new Set<string>();
        expect(operations.length).toBeGreaterThan(0);
        const modules = new Set(operations.map((row) => row.module));
        for (const module of modules) {
            expect(names[module], module).toBeTruthy();
            const label = getIntegrationRestrictionLabel('module:' + module, t);
            expect(label).toContain(names[module]);
            labels.add(label);
        }
        for (const { module, action } of operations) {
            const description = operationsByName[module + '_' + action];
            expect(description, action).toBeTruthy();
            const label = getIntegrationRestrictionLabel(module + '.' + action, t);
            expect(label).toContain(names[module]);
            expect(label).toContain(description);
            labels.add(label);
        }
        expect(labels.size).toBe(modules.size + operations.length);
    });
});
