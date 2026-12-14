import { act, render, renderHook, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeAll, beforeEach, describe, expect, it } from 'vitest';

import { MotionPreferences } from '@/components/ui/MotionPreferences';
import {
    INSTANT_TRANSITION,
    MOTION_TRANSITIONS,
    useMotionTransition,
    usePrefersReducedMotion,
} from '@/lib/motion';

/**
 * MotionPreferences contract (#191, C2-g3): the app-wide provider (mounted once in App.tsx) is what
 * opts the app into the user's `prefers-reduced-motion` setting. Inside it the motion hooks follow
 * the OS setting (a consumer mounted after a change reads the new value); outside it the setting is
 * not read.
 */

/** A controllable `prefers-reduced-motion` query; flipping it notifies Framer's listeners. */
const reducedMotionQuery = (() => {
    let matches = false;
    const listeners = new Set<(event: { matches: boolean }) => void>();
    return {
        query: {
            get matches() { return matches; },
            media: '(prefers-reduced-motion)',
            addListener: (listener: (event: { matches: boolean }) => void) => listeners.add(listener),
            removeListener: (listener: (event: { matches: boolean }) => void) => listeners.delete(listener),
            addEventListener: (_type: string, listener: (event: { matches: boolean }) => void) => listeners.add(listener),
            removeEventListener: (_type: string, listener: (event: { matches: boolean }) => void) => listeners.delete(listener),
        },
        set(next: boolean) {
            matches = next;
            listeners.forEach((listener) => listener({ matches: next }));
        },
    };
})();

beforeAll(() => {
    Object.defineProperty(window, 'matchMedia', {
        configurable: true,
        value: (media: string) => (media.includes('prefers-reduced-motion')
            ? reducedMotionQuery.query
            : { matches: false, media, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
    });
});

beforeEach(() => reducedMotionQuery.set(false));

function Preferences({ children }: { children: ReactNode }) {
    return <MotionPreferences>{children}</MotionPreferences>;
}

const useMotionState = () => ({
    reduced: usePrefersReducedMotion(),
    overlay: useMotionTransition('overlay'),
});

describe('MotionPreferences contract (#191)', () => {
    it('renders its children as they are, with no element of its own', () => {
        const { container } = render(
            <MotionPreferences>
                <p>Risk register</p>
            </MotionPreferences>,
        );
        expect(container.childElementCount).toBe(1);
        expect(container.firstElementChild).toBe(screen.getByText('Risk register'));
    });

    it('keeps named transitions when the user allows motion', () => {
        const { result } = renderHook(useMotionState, { wrapper: Preferences });
        expect(result.current.reduced).toBe(false);
        expect(result.current.overlay).toBe(MOTION_TRANSITIONS.overlay);
    });

    it('makes every Framer tween instant when the OS asks for reduced motion', () => {
        reducedMotionQuery.set(true);
        const { result } = renderHook(useMotionState, { wrapper: Preferences });
        expect(result.current.reduced).toBe(true);
        expect(result.current.overlay).toEqual(INSTANT_TRANSITION);
    });

    it('applies an OS setting changed while the app is open to the next consumer that mounts', () => {
        const before = renderHook(useMotionState, { wrapper: Preferences });
        expect(before.result.current.reduced).toBe(false);
        act(() => reducedMotionQuery.set(true));
        // Framer reads the preference when a consumer mounts (the next dialog, disclosure or chip).
        const after = renderHook(useMotionState, { wrapper: Preferences });
        expect(after.result.current.reduced).toBe(true);
        expect(after.result.current.overlay).toEqual(INSTANT_TRANSITION);
    });

    it('is what opts the app in: without it the OS setting is not read', () => {
        reducedMotionQuery.set(true);
        const { result } = renderHook(useMotionState);
        expect(result.current.reduced).toBe(false);
        expect(result.current.overlay).toBe(MOTION_TRANSITIONS.overlay);
    });
});
