import { ListTree } from 'lucide-react';

import { Button } from '@/components/ui/button';
import { useTranslation } from '@/i18n/hooks';

type Section = [id: string, label: string, visible?: boolean];

function jumpToSection(id: string) {
    const section = document.getElementById(id);
    if (!section) return;
    const target = section.querySelector<HTMLElement>('h2, h3') ?? section;
    // Keep filters, return context and in-progress forms on the existing route.
    target.tabIndex = -1;
    target.focus({ preventScroll: true });
    section.scrollIntoView({ block: 'start' });
}

/** Shortcuts to the sections rendered by the current record and permissions. */
export function DetailSectionNav({ sections }: { sections: Section[] }) {
    const { t } = useTranslation('common');
    const visible = sections.filter(([, , show = true]) => show);
    if (visible.length < 2) return null;
    const label = t('labels.jump_to_section');
    return (
        <nav aria-label={label} className="flex flex-wrap items-center gap-1 border-y border-border py-2">
            <span className="me-2 inline-flex items-center gap-2 text-sm font-medium text-muted-foreground">
                <ListTree aria-hidden="true" className="h-4 w-4" />
                {label}
            </span>
            {visible.map(([id, title]) => (
                <Button
                    key={id}
                    type="button"
                    variant="ghost"
                    size="compact"
                    aria-controls={id}
                    onClick={() => jumpToSection(id)}
                    className="text-accent-text"
                >
                    {title}
                </Button>
            ))}
        </nav>
    );
}
