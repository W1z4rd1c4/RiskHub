import { afterEach, describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { toSafeT } from '@/i18n/hooks';

// `toSafeT` adapts a raw i18next `t` (here `getFixedT`) to the repo's `SafeTFunction`
// call shapes, the same normalisation `useTranslation()` applies inside React.
describe('toSafeT()', () => {
    afterEach(async () => {
        await i18n.changeLanguage('en');
    });

    it('turns a fallback string into the defaultValue, with or without options', () => {
        const t = toSafeT(i18n.getFixedT('en', 'common'));

        expect(t('missing.key', 'Fallback')).toBe('Fallback');
        expect(t('missing.key', 'Hello {{name}}', { name: 'Ada' })).toBe('Hello Ada');
        expect(t('missing.key', { defaultValue: 'Object fallback' })).toBe('Object fallback');
    });

    it('looks errorKeys.* keys up in the errorKeys namespace of the bound language', () => {
        const t = toSafeT(i18n.getFixedT('cs', 'vendors'));
        const raw = i18n.getFixedT('cs', 'errorKeys');

        expect(t('errorKeys.unknown')).toBe(raw('unknown'));
        expect(t('errorKeys.unknown')).not.toBe('unknown');
    });

    it('keeps Czech plural selection for runtime-built keys', () => {
        const t = toSafeT(i18n.getFixedT('cs', 'controls'));
        const key = ['audit_trail', 'total_records'].join('.');

        expect(t(key, { count: 1 })).toBe('Celkem 1 záznam');
        expect(t(key, { count: 3 })).toBe('Celkem 3 záznamy');
        expect(t(key, { count: 5 })).toBe('Celkem 5 záznamů');
        expect(t(key, { count: 1.5 })).toBe('Celkem 1.5 záznamu');
    });
});
