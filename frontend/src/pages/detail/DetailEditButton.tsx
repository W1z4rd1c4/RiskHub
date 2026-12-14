import { Pencil } from 'lucide-react';

import { Button } from '@/components/ui/button';

interface DetailEditButtonProps {
    /** Translated, visible entity label ("Edit risk"); it is also the accessible name. */
    label: string;
    onClick: () => void;
    'data-testid'?: string;
}

/**
 * The ordinary Edit action of an entity detail header (#186, audit 2026-09-30
 * §4.7 action-row contract, PG-08): always a labelled `outline` secondary with the
 * `Pencil` icon, never icon-only, accent or a per-entity icon. The page keeps its
 * capability gate and decides what editing opens (edit route or edit dialog).
 */
export function DetailEditButton({ label, onClick, 'data-testid': testId }: DetailEditButtonProps) {
    return (
        <Button type="button" variant="outline" onClick={onClick} data-testid={testId}>
            <Pencil aria-hidden="true" />
            {label}
        </Button>
    );
}
