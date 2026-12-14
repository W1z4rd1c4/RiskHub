import type { ReactNode } from 'react';
import { MotionConfig } from 'framer-motion';

/**
 * The app-wide motion preference (mounted once in `App.tsx`, #191): Framer follows the user's
 * `prefers-reduced-motion` setting, and `useMotionTransition` / `usePrefersReducedMotion`
 * (`lib/motion.ts`) read the same setting.
 */
export function MotionPreferences({ children }: { children: ReactNode }) {
    return <MotionConfig reducedMotion="user">{children}</MotionConfig>;
}
