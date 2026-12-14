import { expect } from 'vitest';

// Vitest's asymmetric factories return any. Keep matcher values opaque when
// embedding them inside expected objects so they cannot leak unsafe properties.
export function anything(): unknown {
    return expect.anything();
}

export function objectContaining(sample: Record<string, unknown>): unknown {
    return expect.objectContaining(sample);
}

// jest-dom types the expected value of text matchers such as
// toHaveAccessibleDescription as string | RegExp | the received element, so an
// untyped asymmetric factory (expect.stringContaining) is an unsafe argument.
// A RegExp with every special character escaped keeps the substring semantics.
export function containingText(text: string): RegExp {
    return new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
}
