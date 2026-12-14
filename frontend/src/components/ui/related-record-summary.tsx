import * as React from 'react';
import { Archive, ArrowRight } from 'lucide-react';
import { Link } from 'react-router-dom';

import { ENTITY_IDENTIFIER_CLASS } from '@/components/layout/PageHeader';
import { Badge } from '@/components/ui/badge';
import { CARD_TITLE_ROLE_CLASS, Card } from '@/components/ui/card';
import { cn } from '@/lib/utils';

/**
 * RelatedRecordSummary (#188, UIC-11/12): the one presentation of a record linked
 * to the record on screen (a Control's risks, a Risk's controls / KRIs / vendors,
 * a KRI's risk, a Vendor's risks / controls).
 *
 * Two variants share the same slot rules:
 *
 * - `compact` (default): a collection card in a grid, `padding="compact"`;
 * - `expanded`: the primary single relationship, `padding="default"`, with the
 *   identity and body beside the metadata and action column at `lg`.
 *
 * Slots, in reading order: `kind` (eyebrow caption) → `identifier` (its own
 * element) → `title` (an `h3` by default) → status row (the archived status, then the
 * domain `statuses` badges) → `description` → `metadata` (`dl`) → `children`
 * (a domain body such as a gauge) → the action slot.
 *
 * Surface: a nested panel (`Card tone="nested"`), because summaries sit inside a
 * section card. Only a summary with an `action` is interactive (hover surface and
 * a pointer over the whole card); a static summary has no hover affordance.
 *
 * Action: one native `button` (`onActivate`) or router link (`href`) stretched
 * over the card (`after:inset-0`), so the card is one keyboard stop without
 * nesting interactive content. Without a `label` the action is the title itself;
 * with a `label` it is the visible action copy in the action slot, named by the
 * title and that copy.
 *
 * Identity (D1, #185/#188): the business identifier is its own element
 * (`ENTITY_IDENTIFIER_CLASS`) and the action's accessible description; it is
 * never part of the title, the heading or the action's accessible name. The
 * heading may hold the action (a link or button inside it), never the reverse.
 *
 * Archived: `archivedLabel` (the domain's translated lifecycle label) renders an
 * explicit neutral status with an icon; the summary is never dimmed and its
 * action stays enabled (archived does not mean disabled).
 *
 * Domain modules keep labels, status tones and meaning: they pass translated
 * text and `Badge`s (md, the default size) and never restyle the frame.
 */
export type RelatedRecordSummaryVariant = 'compact' | 'expanded';

export interface RelatedRecordMetadataItem {
    /** Stable React key. */
    id: string;
    label: React.ReactNode;
    value: React.ReactNode;
    /** Secondary line under the value (e.g. an owner's e-mail). */
    detail?: React.ReactNode;
}

interface RelatedRecordActionBase {
    /** Visible action copy; moves the action from the title to the action slot. */
    label?: React.ReactNode;
    /** Test id of the visible action copy. */
    labelTestId?: string;
}

export type RelatedRecordAction =
    | (RelatedRecordActionBase & { href: string; onActivate?: never })
    | (RelatedRecordActionBase & { onActivate: (event: React.MouseEvent<HTMLButtonElement>) => void; href?: never });

export interface RelatedRecordSummaryProps {
    variant?: RelatedRecordSummaryVariant;
    title: React.ReactNode;
    /** Follow the document outline: `h3` under a section `h2`, `h4` under a group `h3`. */
    titleAs?: 'h3' | 'h4';
    /** Business identifier (e.g. `R-0042`), never a database id. */
    identifier?: React.ReactNode;
    /** Record-type caption (eyebrow). */
    kind?: React.ReactNode;
    /** Translated archived label; renders the explicit neutral archived status. */
    archivedLabel?: string;
    /** Domain status badges (tone and label owned by the domain). */
    statuses?: React.ReactNode;
    description?: React.ReactNode;
    metadata?: readonly RelatedRecordMetadataItem[];
    /** Domain body (e.g. a gauge). */
    children?: React.ReactNode;
    action?: RelatedRecordAction;
    className?: string;
    'data-testid'?: string;
}

/** Metadata: label and value on one row in a compact card, stacked in a two-up grid when expanded. */
const METADATA_LIST_CLASS: Record<RelatedRecordSummaryVariant, string> = {
    compact: 'grid gap-2',
    expanded: 'grid gap-4 sm:grid-cols-2 lg:grid-cols-1',
};
const METADATA_ITEM_CLASS: Record<RelatedRecordSummaryVariant, string> = {
    compact: 'flex min-w-0 items-baseline justify-between gap-3',
    expanded: 'min-w-0',
};
const TITLE_CLASS = cn(CARD_TITLE_ROLE_CLASS, '[overflow-wrap:anywhere]');
const STRETCHED_ACTION_CLASS =
    "focus-ring rounded-md after:absolute after:inset-0 after:rounded-xl after:content-['']";
const TITLE_ACTION_CLASS = 'text-left transition-colors group-hover:text-accent-text';
const LABEL_ACTION_CLASS =
    'inline-flex items-center gap-2 text-sm font-semibold text-accent-text group-hover:underline focus-visible:underline';

function ActionElement({
    action,
    className,
    labelledBy,
    describedBy,
    children,
}: {
    action: RelatedRecordAction;
    className: string;
    labelledBy?: string;
    describedBy?: string;
    children: React.ReactNode;
}) {
    const classes = cn(STRETCHED_ACTION_CLASS, className);
    if (action.href !== undefined) {
        return (
            <Link to={action.href} aria-labelledby={labelledBy} aria-describedby={describedBy} className={classes}>
                {children}
            </Link>
        );
    }
    return (
        <button
            type="button"
            onClick={action.onActivate}
            aria-labelledby={labelledBy}
            aria-describedby={describedBy}
            className={classes}
        >
            {children}
        </button>
    );
}

export const RelatedRecordSummary = React.forwardRef<HTMLElement, RelatedRecordSummaryProps>(function RelatedRecordSummary({
    variant = 'compact',
    title,
    titleAs: Heading = 'h3',
    identifier,
    kind,
    archivedLabel,
    statuses,
    description,
    metadata,
    children,
    action,
    className,
    'data-testid': testId,
}, ref) {
    const headingId = React.useId();
    const actionLabelId = React.useId();
    const identifierId = React.useId();
    const expanded = variant === 'expanded';
    const hasIdentifier = identifier !== null && identifier !== undefined && identifier !== '';
    const titleIsAction = action !== undefined && action.label === undefined;

    const describedBy = hasIdentifier ? identifierId : undefined;

    const header = (
        <div className="flex min-w-0 flex-col gap-2">
            {kind ? <p className="text-eyebrow">{kind}</p> : null}
            {hasIdentifier ? (
                <p id={identifierId} data-slot="related-record-identifier" className={ENTITY_IDENTIFIER_CLASS}>
                    {identifier}
                </p>
            ) : null}
            <Heading id={headingId} className={TITLE_CLASS}>
                {titleIsAction ? (
                    <ActionElement action={action} className={TITLE_ACTION_CLASS} describedBy={describedBy}>
                        {title}
                    </ActionElement>
                ) : (
                    title
                )}
            </Heading>
            {archivedLabel || statuses ? (
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                    {archivedLabel ? <Badge tone="neutral" icon={Archive}>{archivedLabel}</Badge> : null}
                    {statuses}
                </div>
            ) : null}
        </div>
    );

    const descriptionBlock = description ? (
        <p
            className={cn(
                'text-sm text-muted-foreground [overflow-wrap:anywhere]',
                expanded ? 'max-w-prose whitespace-pre-line' : 'line-clamp-3',
            )}
        >
            {description}
        </p>
    ) : null;

    const metadataBlock = metadata && metadata.length > 0 ? (
        <dl className={METADATA_LIST_CLASS[variant]}>
            {metadata.map((item) => (
                <div key={item.id} className={METADATA_ITEM_CLASS[variant]}>
                    <dt className="text-eyebrow shrink-0">{item.label}</dt>
                    <dd
                        className={cn(
                            'min-w-0 text-sm font-semibold text-foreground [overflow-wrap:anywhere]',
                            expanded ? 'mt-1' : 'text-right',
                        )}
                    >
                        {item.value}
                        {item.detail ? (
                            <span className="block text-xs font-normal text-muted-foreground">{item.detail}</span>
                        ) : null}
                    </dd>
                </div>
            ))}
        </dl>
    ) : null;

    const actionSlot = action && !titleIsAction ? (
        <div className="flex flex-wrap items-center gap-3 border-t border-border pt-4">
            <ActionElement
                action={action}
                className={LABEL_ACTION_CLASS}
                labelledBy={`${headingId} ${actionLabelId}`}
                describedBy={describedBy}
            >
                <span id={actionLabelId} data-testid={action.labelTestId}>{action.label}</span>
                <ArrowRight aria-hidden="true" className="size-4 shrink-0" />
            </ActionElement>
        </div>
    ) : null;

    const body = children ? <div className="min-w-0">{children}</div> : null;

    return (
        <Card
            ref={ref}
            as="article"
            tone="nested"
            padding={expanded ? 'default' : 'compact'}
            interactive={action !== undefined}
            aria-labelledby={headingId}
            data-testid={testId}
            data-related-record={variant}
            data-archived={archivedLabel ? 'true' : undefined}
            data-interactive={action !== undefined ? 'true' : undefined}
            className={cn(
                'group relative min-w-0',
                expanded
                    ? 'grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]'
                    : 'flex h-full flex-col gap-3',
                className,
            )}
        >
            {expanded ? (
                <>
                    <div className="flex min-w-0 flex-col gap-4">
                        {header}
                        {descriptionBlock}
                        {body}
                    </div>
                    <div className="flex min-w-0 flex-col gap-6 lg:border-l lg:border-border lg:pl-6">
                        {metadataBlock}
                        {actionSlot ? <div className="mt-auto">{actionSlot}</div> : null}
                    </div>
                </>
            ) : (
                <>
                    {header}
                    {descriptionBlock}
                    {metadataBlock}
                    {body || actionSlot ? (
                        <div className="mt-auto flex min-w-0 flex-col gap-3">
                            {body}
                            {actionSlot}
                        </div>
                    ) : null}
                </>
            )}
        </Card>
    );
});
RelatedRecordSummary.displayName = 'RelatedRecordSummary';
