import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeAll, describe, expect, it } from 'vitest';

import {
    MOTION_DURATION_MS,
    MOTION_TRANSITIONS,
    REDUCED_MOTION_TRANSITION,
    useMotionTransition,
    type MotionTransitionName,
} from '@/lib/motion';
import { MotionPreferences } from '@/components/ui/MotionPreferences';

const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), '../../../../..');
const tailwindConfig = readFileSync(resolve(repoRoot, 'frontend/tailwind.config.js'), 'utf8');

/** The `transitionDuration` tokens as declared in tailwind.config.js (`fast: '150ms'` …). */
function tailwindDurationTokens(): Record<string, number> {
    const block = /transitionDuration:\s*\{([^}]*)\}/.exec(tailwindConfig)?.[1];
    expect(block, 'tailwind.config.js declares transitionDuration tokens').toBeDefined();
    return Object.fromEntries(
        [...(block ?? '').matchAll(/(\w+):\s*'(\d+)ms'/g)].map(([, name, ms]) => [name, Number(ms)]),
    );
}

/**
 * A controllable `prefers-reduced-motion` media query. Framer reads it once and then follows
 * its change events, so flipping it and notifying the listeners is what a user changing the
 * OS setting does.
 */
const reducedMotionQuery = (() => {
    let matches = false;
    const listeners = new Set<(event: { matches: boolean }) => void>();
    const query = {
        get matches() { return matches; },
        media: '(prefers-reduced-motion)',
        addListener: (listener: (event: { matches: boolean }) => void) => listeners.add(listener),
        removeListener: (listener: (event: { matches: boolean }) => void) => listeners.delete(listener),
        addEventListener: (_type: string, listener: (event: { matches: boolean }) => void) => listeners.add(listener),
        removeEventListener: (_type: string, listener: (event: { matches: boolean }) => void) => listeners.delete(listener),
    };
    return {
        query,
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

function Wrapper({ children }: { children: ReactNode }) {
    return <MotionPreferences>{children}</MotionPreferences>;
}

const NAMES = Object.keys(MOTION_TRANSITIONS) as MotionTransitionName[];

describe('motion vocabulary (#191, UIC-17)', () => {
    it('uses exactly the Tailwind duration tokens, so CSS and Framer transitions agree', () => {
        expect(MOTION_DURATION_MS).toEqual(tailwindDurationTokens());
    });

    it('times every named Framer transition on one of those tokens', () => {
        const tokenSeconds = Object.values(MOTION_DURATION_MS).map((ms) => ms / 1000);
        for (const name of NAMES) {
            expect(tokenSeconds, name).toContain(MOTION_TRANSITIONS[name].duration);
        }
    });

    it.each(NAMES)('plays %s at its named duration when the user allows motion', (name) => {
        reducedMotionQuery.set(false);
        const { result } = renderHook(() => useMotionTransition(name), { wrapper: Wrapper });
        expect(result.current).toBe(MOTION_TRANSITIONS[name]);
        expect(result.current.duration).toBeGreaterThan(0);
    });

    it.each(NAMES)('makes %s instant when the user prefers reduced motion', (name) => {
        reducedMotionQuery.set(true);
        const { result } = renderHook(() => useMotionTransition(name), { wrapper: Wrapper });
        expect(result.current).toBe(REDUCED_MOTION_TRANSITION);
        expect(result.current.duration).toBe(0);
    });
});
