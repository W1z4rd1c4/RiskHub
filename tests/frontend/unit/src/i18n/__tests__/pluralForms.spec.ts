import { describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { toSafeT } from '@/i18n/hooks';

// The unit-test i18n singleton bundles every locale, so a fixed translator per language
// exercises the real en/cs resources without changing the global language.
const cs = i18n.getFixedT('cs', ['common', 'controls', 'risks', 'admin', 'ictRegisterDq']);
const en = i18n.getFixedT('en', ['common', 'controls', 'risks', 'admin', 'ictRegisterDq']);

describe('locale plural families (GAP-B-14)', () => {
  it('selects Czech one/few/many/other forms by grammatical number', () => {
    expect(cs('controls:audit_trail.total_records', { count: 1 })).toBe('Celkem 1 záznam');
    expect(cs('controls:audit_trail.total_records', { count: 3 })).toBe('Celkem 3 záznamy');
    expect(cs('controls:audit_trail.total_records', { count: 5 })).toBe('Celkem 5 záznamů');
    expect(cs('controls:audit_trail.total_records', { count: 1.5 })).toBe('Celkem 1.5 záznamu');
    expect(cs('risks:register.filters.active_count', { count: 2 })).toBe('2 aktivní filtry');
    expect(cs('risks:register.filters.active_count', { count: 11 })).toBe('11 aktivních filtrů');
    expect(cs('common:department_detail.health.critical_vendors', { count: 2 })).toBe('2 kritičtí');
  });

  it('selects English one/other forms', () => {
    expect(en('controls:audit_trail.total_records', { count: 1 })).toBe('1 Total Record');
    expect(en('controls:audit_trail.total_records', { count: 0 })).toBe('0 Total Records');
    expect(en('common:department_detail.health.kri_breaches', { count: 1 })).toBe('1 breach');
    expect(en('risks:register.filters.active_count', { count: 3 })).toBe('3 active filters');
  });

  it('agrees the noun with the total when a shown/total pair is rendered', () => {
    expect(en('admin:access.of_users', { shown: 1, count: 1 })).toBe('1 of 1 user');
    expect(en('admin:access.of_users', { shown: 2, count: 8 })).toBe('2 of 8 users');
    expect(cs('admin:access.of_users', { shown: 1, count: 1 })).toBe('1 z 1 uživatele');
    expect(cs('ictRegisterDq:rows_scoped', { shown: 5, count: 7 })).toContain('z 7 řádků');
  });

  it('never renders the raw key for a Czech fraction when a family has no _many form', async () => {
    // Every cs family without `_many` also has its plain key, which i18next resolves first.
    expect(cs('risks:columns.control_count', { count: 1.5 })).toBe('1.5 kontrol');

    // Without a plain key, the missing `_many` form falls back to `_other` of the same
    // language (CLDR lateral inheritance, i18next 27.1+), not to the raw key.
    const instance = i18n.createInstance();
    await instance.init({
      lng: 'cs',
      fallbackLng: 'en',
      resources: {
        cs: { common: { items_one: '{{count}} položka', items_few: '{{count}} položky', items_other: '{{count}} položek' } },
      },
    });
    const t = toSafeT(instance.getFixedT('cs', 'common'));
    expect(t('items', { count: 1 })).toBe('1 položka');
    expect(t('items', { count: 4 })).toBe('4 položky');
    expect(t('items', { count: 1.5 })).toBe('1.5 položek');
  });

  it('silently renders _other for a missing Czech _few form, so validate-plurals is the guard', async () => {
    // docs/LOCALIZATION.md: i18next 27 resolves a missing cs form within Czech; it neither
    // falls back to English nor reports a missing key. validate-plurals requires cs one/few/other.
    const missingKeys: string[] = [];
    const instance = i18n.createInstance();
    await instance.init({
      lng: 'cs',
      fallbackLng: 'en',
      saveMissing: true,
      missingKeyHandler: (_lngs, _ns, key) => {
        missingKeys.push(key);
      },
      resources: {
        cs: { common: { items_one: '{{count}} položka', items_other: '{{count}} položek' } },
        en: { common: { items_one: '{{count}} item', items_other: '{{count}} items' } },
      },
    });
    const t = toSafeT(instance.getFixedT('cs', 'common'));
    expect(t('items', { count: 3 })).toBe('3 položek');
    expect(missingKeys).toEqual([]);
  });
});
