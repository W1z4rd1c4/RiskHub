import { expect } from 'vitest';

/**
 * WCAG 2.5.3 Label in Name, measured the way axe-core's
 * `label-content-name-mismatch` rule measures it: the element's text nodes are
 * concatenated without separators, both strings are reduced to words
 * (punctuation dropped, case folded) and the visible words must appear, in
 * order and contiguously, in the `aria-label`.
 *
 * jsdom has no layout, so text is taken from `textContent`; keep icons
 * text-free (`aria-hidden` SVGs) for this to match what is painted.
 */
function words(text: string): string[] {
    return text
        .normalize('NFKD')
        .toLowerCase()
        .replace(/[^\p{L}\p{N}]+/gu, ' ')
        .split(/\s+/)
        .filter(Boolean);
}

function containsContiguously(haystack: string[], needle: string[]): boolean {
    for (let start = 0; start + needle.length <= haystack.length; start += 1) {
        if (needle.every((word, offset) => haystack[start + offset] === word)) return true;
    }
    return false;
}

export function expectLabelInName(element: HTMLElement): void {
    const name = element.getAttribute('aria-label') ?? '';
    const visible = element.textContent ?? '';
    expect(name, 'element must carry an aria-label').not.toBe('');
    expect(
        containsContiguously(words(name), words(visible)),
        `visible text "${visible}" must appear as words in accessible name "${name}"`,
    ).toBe(true);
}
