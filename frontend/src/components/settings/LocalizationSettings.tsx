import { useId } from 'react';
import { Globe } from 'lucide-react';
import { useLanguage, useTranslation } from '@/i18n/hooks';
import type { SupportedLanguage } from '@/i18n';
import { RadioGroup, type RadioGroupOption } from '@/components/ui/radio-group';
import { PreferenceSyncStatus } from './PreferenceSyncStatus';

const languages = [
    { code: 'en', flag: '🇬🇧' },
    { code: 'cs', flag: '🇨🇿' },
] as const;

export function LocalizationSettings() {
    const { t } = useTranslation('settings');
    const { language, setLanguage, syncStatus, retryLanguageSync, revertLanguage } = useLanguage();
    const headingId = useId();

    // GAP-C-15: a native radio group exposes the selected language (`checked`),
    // and the flag emoji is decorative (`aria-hidden`), so it is not read aloud.
    const languageOptions: RadioGroupOption<SupportedLanguage>[] = languages.map((lang) => ({
        value: lang.code,
        label: (
            <span className="flex items-center gap-4">
                <span aria-hidden="true" className="text-3xl">{lang.flag}</span>
                <span lang={lang.code}>{t(`languages.${lang.code}`)}</span>
            </span>
        ),
        testId: `language-${lang.code}`,
    }));

    return (
        <div className="space-y-8">
            {/* Language Selection Section */}
            <section>
                <h2 id={headingId} className="text-lg font-semibold mb-2 flex items-center gap-2">
                    <Globe aria-hidden="true" className="h-5 w-5 text-accent-text" />
                    {t('localization.language')}
                </h2>
                <p className="text-muted-foreground text-sm mb-6">
                    {t('localization.language_description')}
                </p>

                <RadioGroup<SupportedLanguage>
                    variant="card"
                    aria-labelledby={headingId}
                    value={language}
                    onValueChange={setLanguage}
                    options={languageOptions}
                    className="grid gap-4 space-y-0 md:grid-cols-2"
                />
            </section>

            <p className="text-sm text-muted-foreground">
                {t('localization.preference_persistence_note')}
            </p>
            <PreferenceSyncStatus
                status={syncStatus}
                onRetry={retryLanguageSync}
                onRevert={revertLanguage}
            />
        </div>
    );
}
