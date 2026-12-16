import { useLayoutEffect, useRef, type ReactNode } from 'react';
import { X } from 'lucide-react';

import { Button } from '@/components/ui/button';

/**
 * The "added filter" card a register filter bar renders inside
 * `RegisterListToolbar` for each optional filter the user added (audit §4.13,
 * GAP-D-22): one tokenised `bg-nested` surface (the former Vendor recipe) with
 * a named remove button in the corner, instead of a copied class string per
 * register.
 */
export interface RegisterFilterCardProps {
    /** Accessible name of the remove button, e.g. "Remove filter: Owner". */
    removeLabel: string;
    onRemove: () => void;
    children: ReactNode;
    'data-testid'?: string;
}

export function RegisterFilterCard({ removeLabel, onRemove, children, 'data-testid': testId }: RegisterFilterCardProps) {
    const card = useRef<HTMLDivElement>(null);
    const changed = useRef<HTMLInputElement | null>(null);

    // Query changes intentionally clear the previous options. If the checkbox
    // returns with the fresh response, restore it by value, never by position.
    useLayoutEffect(() => {
        const previous = changed.current;
        if (!previous || previous.isConnected || !card.current) return;
        if (document.activeElement !== document.body) {
            changed.current = null;
            return;
        }
        const options = card.current.querySelectorAll<HTMLInputElement>('input[type=checkbox][value]');
        const replacement = Array.from(options).find((option) => option.value === previous.value);
        if (!replacement) return;
        changed.current = null;
        replacement.focus();
    });

    useLayoutEffect(() => {
        const cancel = () => { changed.current = null; };
        document.addEventListener('keydown', cancel, true);
        document.addEventListener('pointerdown', cancel, true);
        document.addEventListener('focusin', cancel, true);
        return () => {
            document.removeEventListener('keydown', cancel, true);
            document.removeEventListener('pointerdown', cancel, true);
            document.removeEventListener('focusin', cancel, true);
        };
    }, []);

    return (
        <div
            ref={card}
            className="relative rounded-xl border border-border bg-nested p-2 pr-12"
            data-testid={testId}
            onChangeCapture={({ target }) => {
                changed.current = target instanceof HTMLInputElement && target === document.activeElement
                    && target.type === 'checkbox' && target.hasAttribute('value') ? target : null;
            }}
        >
            <Button
                variant="secondary"
                size="iconCompact"
                aria-label={removeLabel}
                onClick={onRemove}
                className="absolute right-1 top-1"
            >
                <X aria-hidden="true" />
            </Button>
            {children}
        </div>
    );
}
