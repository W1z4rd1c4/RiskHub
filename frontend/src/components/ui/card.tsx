import * as React from 'react';
import type { MotionProps } from 'framer-motion';
import type { LucideIcon } from 'lucide-react';

import { cn } from '@/lib/utils';

/**
 * Card surfaces (audit 2026-09-30 §4.10, D5): `glass` is the canonical,
 * theme-aware card surface. Rules:
 *
 * - a page section is a `Card` with a `CardHeader` whose title is an `h2`;
 * - never nest `glass` in `glass`: an inner panel uses `tone="nested"`;
 * - never double-pad: pick one `padding` step on the card instead of adding
 *   padding to its children (`padding="none"` for edge-to-edge tables).
 */
const CARD_PADDING = {
    none: 'p-0',
    compact: 'p-4',
    default: 'p-6',
} as const;

/** Cards use the 16px radius; nested panels the 14px radius (tailwind.config.js radius roles). */
const CARD_TONE = {
    default: 'glass rounded-2xl',
    nested: 'rounded-xl border border-border bg-nested text-nested-foreground',
} as const;

export type CardPadding = keyof typeof CARD_PADDING;
export type CardTone = keyof typeof CARD_TONE;

export interface CardSurfaceOptions {
    padding?: CardPadding;
    tone?: CardTone;
    interactive?: boolean;
}

/**
 * The card surface classes `Card` renders, for a host element that cannot be a
 * `Card` itself: a router `Link`, a `TabPanel`, the root of a `state.tsx` state, a
 * `form`, or a surface applied conditionally (#188). There is no `glass-card`
 * class: the UI ratchet holds `raw-glass-card` at zero.
 */
export function cardClassName({ padding = 'default', tone = 'default', interactive = false }: CardSurfaceOptions = {}): string {
    return cn(CARD_TONE[tone], CARD_PADDING[padding], interactive && 'interactive-card');
}

export interface CardProps extends React.HTMLAttributes<HTMLElement> {
    /**
     * Rendered element. `button` makes the whole card one native action (group
     * cards that open a drill-down): it gets `type="button"`, a full-width
     * left-aligned layout and the shared focus ring, and keeps the card's own
     * padding, radius and icon sizes (unlike a `Button` restyled as a card).
     */
    as?: 'section' | 'div' | 'article' | 'button';
    /** `none` p-0 · `compact` p-4 · `default` p-6. */
    padding?: CardPadding;
    /** Hover lift for clickable cards (the `interactive-card` recipe). */
    interactive?: boolean;
    /** `default` = glass surface; `nested` = solid inner panel inside another card. */
    tone?: CardTone;
}

export const Card = React.forwardRef<HTMLElement, CardProps>(
    ({ as: Component = 'div', padding = 'default', interactive = false, tone = 'default', className, ...props }, ref) => {
        const isButton = Component === 'button';
        return (
            <Component
                ref={ref as React.Ref<HTMLButtonElement & HTMLDivElement>}
                {...(isButton ? { type: 'button' as const } : null)}
                {...props}
                data-slot="card"
                className={cn(
                    cardClassName({ padding, tone, interactive }),
                    isButton && 'block w-full text-left focus-ring',
                    className,
                )}
            />
        );
    },
);
Card.displayName = 'Card';

export type MotionCardProps = Omit<CardProps, keyof MotionProps> & MotionProps & {
    children?: React.ReactNode;
};

type MotionCardComponent = React.ComponentType<MotionCardProps & React.RefAttributes<HTMLElement>>;

const MOTION_ONLY_PROPS = new Set([
    'animate',
    'custom',
    'drag',
    'dragConstraints',
    'dragControls',
    'dragDirectionLock',
    'dragElastic',
    'dragListener',
    'dragMomentum',
    'dragPropagation',
    'dragSnapToOrigin',
    'dragTransition',
    'exit',
    'inherit',
    'initial',
    'layout',
    'layoutDependency',
    'layoutId',
    'layoutRoot',
    'layoutScroll',
    'onAnimationComplete',
    'onAnimationStart',
    'onDirectionLock',
    'onDrag',
    'onDragEnd',
    'onDragStart',
    'onDragTransitionEnd',
    'onHoverEnd',
    'onHoverStart',
    'onLayoutAnimationComplete',
    'onLayoutAnimationStart',
    'onPan',
    'onPanEnd',
    'onPanSessionStart',
    'onPanStart',
    'onTap',
    'onTapCancel',
    'onTapStart',
    'onUpdate',
    'onViewportEnter',
    'onViewportLeave',
    'transformTemplate',
    'transition',
    'variants',
    'viewport',
    'whileDrag',
    'whileFocus',
    'whileHover',
    'whileInView',
    'whileTap',
]);

let resolvedMotionCard: MotionCardComponent | null = null;
let motionCardPromise: Promise<MotionCardComponent | null> | null = null;

function loadMotionCard(): Promise<MotionCardComponent | null> {
    if (!motionCardPromise) {
        motionCardPromise = import('framer-motion')
            .then(({ motion: framerMotion }) => {
                const component = framerMotion.create(Card) as unknown as MotionCardComponent;
                component.displayName = 'MotionCard';
                resolvedMotionCard = component;
                return component;
            })
            .catch(() => {
                motionCardPromise = null;
                return null;
            });
    }
    return motionCardPromise;
}

function stripMotionProps(props: MotionCardProps): CardProps {
    const clean: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(props)) {
        if (!MOTION_ONLY_PROPS.has(key)) {
            clean[key] = value;
        }
    }
    return clean as CardProps;
}

/**
 * `Card` driven by Framer Motion (`initial` / `animate` / `variants` / `exit`), for
 * a card that is itself the animated element, so the motion wrapper never adds
 * a second box around the surface. Loads Framer Motion lazily so pages that only
 * import `Card` (such as Login) do not pull Framer's runtime into the initial bundle.
 */
export const MotionCard = React.forwardRef<HTMLElement, MotionCardProps>((props, ref) => {
    const [AnimatedCard, setAnimatedCard] = React.useState<MotionCardComponent | null>(() => resolvedMotionCard);

    React.useEffect(() => {
        if (AnimatedCard) return;
        let active = true;
        void loadMotionCard().then((component) => {
            if (active && component) setAnimatedCard(() => component);
        });
        return () => {
            active = false;
        };
    }, [AnimatedCard]);

    if (AnimatedCard) {
        return <AnimatedCard {...props} ref={ref} />;
    }

    return <Card {...stripMotionProps(props)} ref={ref} />;
});
MotionCard.displayName = 'MotionCard';

/**
 * Title roles (§4.5, ui README "Typography roles"). The recipe follows the role, the element follows
 * the document outline, so each recipe is also usable on a non-heading element: a card title inside
 * a whole-card `button` (where a heading is not allowed) or a stretched-link title.
 */
export const SECTION_TITLE_CLASS = 'font-heading text-xl font-semibold text-foreground';
export const CARD_TITLE_ROLE_CLASS = 'font-heading text-base font-semibold text-foreground';

/** Heading roles (§4.5): section title `h2`, card / subsection title `h3`. */
const CARD_TITLE_CLASS = {
    h2: SECTION_TITLE_CLASS,
    h3: CARD_TITLE_ROLE_CLASS,
} as const;

export type CardTitleLevel = keyof typeof CARD_TITLE_CLASS;

export interface CardTitleProps extends React.HTMLAttributes<HTMLHeadingElement> {
    as?: CardTitleLevel;
}

export const CardTitle = React.forwardRef<HTMLHeadingElement, CardTitleProps>(
    ({ as: Heading = 'h2', className, ...props }, ref) => (
        <Heading ref={ref} {...props} className={cn(CARD_TITLE_CLASS[Heading], className)} />
    ),
);
CardTitle.displayName = 'CardTitle';

export interface CardHeaderProps extends Omit<React.HTMLAttributes<HTMLDivElement>, 'title'> {
    title: React.ReactNode;
    /** Heading level of the title; follow the document outline (default `h2`). */
    titleAs?: CardTitleLevel;
    /** Optional id for the title, e.g. to name the card via `aria-labelledby`. */
    titleId?: string;
    /** Decorative icon before the title. */
    icon?: LucideIcon;
    /** Uppercase eyebrow above the title (`.text-eyebrow`). */
    eyebrow?: React.ReactNode;
    description?: React.ReactNode;
    /** Trailing actions (buttons, links). */
    actions?: React.ReactNode;
    /**
     * Separates the header from the card body with a rule (`border-b`, 16px under the title row)
     * and a 24px gap: the overview summary-card header. Without it the header keeps a 16px gap.
     * The header owns this spacing; callers do not add `mb-*` / `pb-*` / `border-b` classes.
     */
    divider?: boolean;
    /**
     * The header row of a `padding="none"` card whose body runs edge to edge (a table): the header
     * carries the card's own 24px padding and a bottom rule, with no gap below the rule.
     */
    inset?: boolean;
}

/**
 * The one gap between a card header and the card body (plain, with a divider rule, or inset). A header
 * that is the last child of its container (a header row wrapper) keeps no trailing margin.
 */
const CARD_HEADER_SPACING = {
    plain: 'mb-4 last:mb-0',
    divider: 'mb-6 border-b border-border pb-4 last:mb-0',
    inset: 'border-b border-border p-6',
} as const;

export function CardHeader({
    title,
    titleAs = 'h2',
    titleId,
    icon: Icon,
    eyebrow,
    description,
    actions,
    divider = false,
    inset = false,
    className,
    ...props
}: CardHeaderProps) {
    return (
        <div
            data-slot="card-header"
            {...props}
            className={cn(
                'flex flex-wrap items-start justify-between gap-4',
                CARD_HEADER_SPACING[inset ? 'inset' : divider ? 'divider' : 'plain'],
                className,
            )}
        >
            <div className="min-w-0 space-y-1">
                {eyebrow ? <p className="text-eyebrow">{eyebrow}</p> : null}
                <CardTitle as={titleAs} id={titleId} className={cn(Icon && 'flex items-center gap-2')}>
                    {Icon ? <Icon aria-hidden="true" className="size-5 shrink-0 text-accent-text" /> : null}
                    {title}
                </CardTitle>
                {description ? <p className="text-sm text-muted-foreground">{description}</p> : null}
            </div>
            {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
        </div>
    );
}

export type CardBodyProps = React.HTMLAttributes<HTMLDivElement>;

export function CardBody({ className, ...props }: CardBodyProps) {
    return <div {...props} className={cn('min-w-0', className)} />;
}

export type CardFooterProps = React.HTMLAttributes<HTMLDivElement>;

/** Footer actions: `border-t border-border pt-4 flex justify-end gap-3`. */
export function CardFooter({ className, ...props }: CardFooterProps) {
    return <div {...props} className={cn('mt-4 flex justify-end gap-3 border-t border-border pt-4', className)} />;
}
