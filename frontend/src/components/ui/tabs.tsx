import type * as React from 'react';
import { cva } from 'class-variance-authority';
import type { LucideIcon } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import { contentPanelId, contentTabId, useContentTabs } from '@/hooks/useContentTabs';
import { cn } from '@/lib/utils';

/**
 * Tabs (audit 2026-09-30 §4.12, D8, DS-12, #187): the one content-tab primitive,
 * built on `useContentTabs` (roving tabindex; ArrowLeft / ArrowRight / Home / End
 * move and activate; disabled tabs are skipped). No Radix.
 *
 * One recipe for every panel switch — record detail and page-level sections
 * alike: an underline tab strip on a `border-b` divider. The selected tab is the
 * 2px `border-accent` underline with `text-accent-text`, so selection is never
 * colour-only; hover only tints (`bg-tint/5`, `text-foreground`) and focus uses
 * the shared `focus-ring`. Type, icon, hover, focus and disabled tokens are the
 * ones the segmented family (`segmented-control.tsx`) uses; only the selection
 * differs. `size="compact"` is the named density for a tab strip inside a
 * dense widget.
 *
 * A switcher that filters data rather than switching panels is not tabs: use
 * `SegmentedControl` instead.
 */
const TAB_LIST_CLASS = 'flex max-w-full gap-1 overflow-x-auto border-b border-border';

const tabVariants = cva(
    [
        'inline-flex shrink-0 items-center gap-2 whitespace-nowrap rounded-t-md border-b-2 border-transparent font-semibold transition-colors focus-ring',
        'text-muted-foreground hover:bg-tint/5 hover:text-foreground',
        'aria-selected:border-accent aria-selected:text-accent-text aria-selected:hover:text-accent-text',
        'disabled:cursor-not-allowed disabled:opacity-50',
    ],
    {
        variants: {
            size: {
                default: 'px-4 py-2.5 text-sm',
                compact: 'px-3 py-1.5 text-xs',
            },
        },
        defaultVariants: { size: 'default' },
    },
);

export type TabsSize = 'default' | 'compact';

export interface TabItem<T extends string> {
    id: T;
    /** Translated, visible label (also the tab's accessible name). */
    label: React.ReactNode;
    icon?: LucideIcon;
    /** Optional count shown after the label. */
    count?: number;
    disabled?: boolean;
    testId?: string;
}

export interface TabListProps<T extends string> {
    tabs: ReadonlyArray<TabItem<T>>;
    activeTab: T;
    onChange: (tab: T) => void;
    /** Prefix for the tab / panel ids; pair it with the same prefix on `TabPanel`. */
    idPrefix: string;
    /** `default`, or the named `compact` density for a tab strip inside a dense widget. */
    size?: TabsSize;
    /** Accessible name of the tablist. */
    ariaLabel: string;
    className?: string;
    'data-testid'?: string;
}

export function TabList<T extends string>({
    tabs,
    activeTab,
    onChange,
    idPrefix,
    size = 'default',
    ariaLabel,
    className,
    'data-testid': testId,
}: TabListProps<T>) {
    const ids = tabs.map((tab) => tab.id);
    const { getTabProps } = useContentTabs({
        tabs: ids,
        activeTab,
        onChange,
        idPrefix,
        isTabDisabled: (id) => tabs.some((tab) => tab.id === id && tab.disabled),
    });

    return (
        <div
            role="tablist"
            aria-label={ariaLabel}
            aria-orientation="horizontal"
            data-testid={testId}
            className={cn(TAB_LIST_CLASS, className)}
        >
            {tabs.map((tab, index) => {
                const Icon = tab.icon;
                return (
                    <button
                        key={tab.id}
                        {...getTabProps(tab.id, index)}
                        disabled={tab.disabled}
                        data-testid={tab.testId}
                        className={tabVariants({ size })}
                    >
                        {Icon ? <Icon aria-hidden="true" className="size-4 shrink-0" /> : null}
                        {tab.label}
                        {tab.count !== undefined ? (
                            <Badge size="sm" tone="neutral" className="tabular-nums">
                                {tab.count}
                            </Badge>
                        ) : null}
                    </button>
                );
            })}
        </div>
    );
}

export interface TabPanelProps<T extends string>
    extends Omit<React.HTMLAttributes<HTMLDivElement>, 'id' | 'role' | 'hidden' | 'tabIndex'> {
    tab: T;
    activeTab: T;
    idPrefix: string;
    children?: React.ReactNode;
}

/** The panel for `tab`; hidden (but mounted) unless `tab === activeTab`. */
export function TabPanel<T extends string>({ tab, activeTab, idPrefix, children, ...props }: TabPanelProps<T>) {
    const isActive = tab === activeTab;
    return (
        <div
            {...props}
            id={contentPanelId(idPrefix, tab)}
            role="tabpanel"
            aria-labelledby={contentTabId(idPrefix, tab)}
            tabIndex={isActive ? 0 : -1}
            hidden={!isActive}
        >
            {children}
        </div>
    );
}
