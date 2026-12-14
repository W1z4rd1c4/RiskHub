import { useReducedMotionConfig, type Transition } from 'framer-motion';

/**
 * Motion vocabulary (#191, UIC-17). `components/ui/README.md` "Motion vocabulary" names
 * every transition the app uses and the interaction each one clarifies.
 *
 * The durations are the Tailwind `transitionDuration` tokens (`duration-fast` / `-base` /
 * `-slow` in `tailwind.config.js`), so a CSS transition and a Framer transition with the
 * same name take the same time; `tests/frontend/unit/src/lib/motion.test.tsx` keeps the two in step.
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
    /** Disclosure: a panel opening to its content height, or a filter chip appearing / leaving. */
    disclosure: { duration: seconds(MOTION_DURATION_MS.base), ease: 'easeOut' },
    /** A value mark moving to a new reading (gauge pointer, progress fill). */
    valueChange: { duration: seconds(MOTION_DURATION_MS.slow), ease: 'easeOut' },
} as const satisfies Record<string, Transition>;

export type MotionTransitionName = keyof typeof MOTION_TRANSITIONS;

/**
 * No tween: a value that must read at once (a readiness fill on mount, a tree-row indent) and
 * what every named transition becomes under `prefers-reduced-motion: reduce`.
 */
export const INSTANT_TRANSITION = { duration: 0 } as const satisfies Transition;

/** What every named transition becomes under `prefers-reduced-motion: reduce`. */
export const REDUCED_MOTION_TRANSITION = INSTANT_TRANSITION;

/**
 * The named transition, or an instant one when the user asked for reduced motion.
 *
 * `<MotionConfig reducedMotion="user">` (App.tsx) only removes transform and layout
 * animation; opacity fades, height disclosures and attribute tweens (an SVG `cx`) would still
 * play. Every Framer tween (enter, exit, disclosure, layout, value change) takes its timing from
 * here (`useMotionTransition` or `INSTANT_TRANSITION`) so the preference removes all of it; a
 * numeric `duration:` anywhere else in a Framer file fails the UI ratchet (`motion-duration`).
 * Only gesture feedback (`whileHover` / `whileTap` transforms) keeps Framer's default spring,
 * and MotionConfig drops those transforms under reduced motion.
 */
export function useMotionTransition(name: MotionTransitionName): Transition {
    return usePrefersReducedMotion() ? REDUCED_MOTION_TRANSITION : MOTION_TRANSITIONS[name];
}

/**
 * Whether the user asked for reduced motion (follows `<MotionConfig reducedMotion>`, "user" =
 * the OS / browser preference). An instant transition still paints its `initial` pose for one
 * frame, so a consumer whose entrance would otherwise flash passes `initial={false}` when this
 * is true and mounts directly at its final pose.
 */
export function usePrefersReducedMotion(): boolean {
    return useReducedMotionConfig() === true;
}
