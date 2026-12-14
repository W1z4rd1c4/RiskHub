import type { ReactNode } from 'react';
import { MotionConfig, useReducedMotionConfig, type Transition } from 'framer-motion';

/**
 * Motion vocabulary (#191, UIC-17). `components/ui/README.md` "Motion vocabulary" names
 * every transition the app uses and the interaction each one clarifies.
 *
 * The durations are the Tailwind `transitionDuration` tokens (`duration-fast` / `-base` /
 * `-slow` in `tailwind.config.js`), so a CSS transition and a Framer transition with the
 * same name take the same time; `motion.test.ts` keeps the two in step.
 */
export const MOTION_DURATION_MS = {
    fast: 150,
    base: 200,
    slow: 300,
} as const;

const seconds = (milliseconds: number) => milliseconds / 1000;

/** Named Framer transitions. Page and section entrances have none: content renders in place. */
export const MOTION_TRANSITIONS = {
    /** Overlay backdrop appearing behind a dialog: opacity only. */
    overlay: { duration: seconds(MOTION_DURATION_MS.base) },
    /** Dialog surface rising into place from 95 % scale and 10px below. */
    surface: { duration: seconds(MOTION_DURATION_MS.base), ease: 'easeOut' },
    /** A value mark moving to a new reading (gauge pointer, progress fill). */
    valueChange: { duration: seconds(MOTION_DURATION_MS.slow), ease: 'easeOut' },
} as const satisfies Record<string, Transition>;

export type MotionTransitionName = keyof typeof MOTION_TRANSITIONS;

/** What every named transition becomes under `prefers-reduced-motion: reduce`. */
export const REDUCED_MOTION_TRANSITION = { duration: 0 } as const satisfies Transition;

/** Dialog surface entrance/exit pose for the `surface` transition. */
export const SURFACE_ENTRANCE = {
    initial: { scale: 0.95, y: 10 },
    animate: { scale: 1, y: 0 },
    exit: { scale: 0.95, y: 10 },
} as const;

/** Backdrop entrance/exit pose for the `overlay` transition. */
export const OVERLAY_ENTRANCE = {
    initial: { opacity: 0 },
    animate: { opacity: 1 },
    exit: { opacity: 0 },
} as const;

/**
 * The named transition, or an instant one when the user asked for reduced motion.
 *
 * `<MotionConfig reducedMotion="user">` (App.tsx) only removes transform and layout
 * animation; opacity fades and attribute tweens (an SVG `cx`) would still play. Every
 * Framer consumer takes its timing from here so the preference removes all of it.
 */
export function useMotionTransition(name: MotionTransitionName): Transition {
    // Follows `<MotionConfig reducedMotion>` ("user" = the OS / browser preference).
    const prefersReducedMotion = useReducedMotionConfig();
    return prefersReducedMotion ? REDUCED_MOTION_TRANSITION : MOTION_TRANSITIONS[name];
}

/**
 * The app-wide motion preference (mounted once in `App.tsx`): Framer follows the user's
 * `prefers-reduced-motion` setting, and `useMotionTransition` reads the same setting.
 */
export function MotionPreferences({ children }: { children: ReactNode }) {
    return <MotionConfig reducedMotion="user">{children}</MotionConfig>;
}
