import { expect } from 'vitest';

/**
 * WCAG 2.5.3 Label in Name, measured the way axe-core's
 * `label-content-name-mismatch` rule measures it: the element's painted text
 * nodes are concatenated without separators, both strings are reduced to
 * words (parenthetical text and punctuation dropped, case and diacritics
 * folded) and the visible words must appear, in order and contiguously, in the
 * `aria-label`.
 *
 * Deliberately stricter than axe in two places: accented letters stay whole
 * words (axe turns the combining mark after NFKD into a word break, so "padek"
 * would pass inside "Výpadek"), and text axe calls inconclusive (a lone symbol)
 * must still match.
 *
 * jsdom has no layout or stylesheet, so "painted" means: not `hidden`, not
 * `display: none` / `visibility: hidden`, and not the `sr-only` utility.
 * Text hidden only from assistive technology (`aria-hidden`) is still painted
 * and still counts; keep icons text-free (`aria-hidden` SVGs).
 */
const VISUALLY_HIDDEN_CLASS = 'sr-only';
const UNRENDERED_ELEMENTS = new Set(['SCRIPT', 'STYLE', 'TEMPLATE', 'NOSCRIPT']);

function removeParentheticals(text: string): string {
    let previous: string;
    let current = text;
    do {
        previous = current;
        current = current.replace(/\([^()]*\)/g, '');
    } while (current !== previous);
    return current;
}

function words(text: string): string[] {
    return removeParentheticals(text.normalize('NFKD').replace(/\p{M}/gu, ''))
        .toLowerCase()
        .replace(/[^\p{L}\p{N}]+/gu, ' ')
        .split(/\s+/)
        .filter(Boolean);
}

function isPainted(element: Element): boolean {
    if (UNRENDERED_ELEMENTS.has(element.tagName)) return false;
    if (element instanceof HTMLElement && element.hidden) return false;
    if (element.classList.contains(VISUALLY_HIDDEN_CLASS)) return false;
    const style = window.getComputedStyle(element);
    return style.display !== 'none' && style.visibility !== 'hidden';
}

function paintedText(node: Node): string {
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue ?? '';
    if (!(node instanceof Element)) return '';
    if (node.tagName === 'BR') return ' ';
    if (!isPainted(node)) return '';
    return Array.from(node.childNodes, paintedText).join('');
}

function containsContiguously(haystack: string[], needle: string[]): boolean {
    for (let start = 0; start + needle.length <= haystack.length; start += 1) {
        if (needle.every((word, offset) => haystack[start + offset] === word)) return true;
    }
    return false;
}

export function expectLabelInName(element: HTMLElement): void {
    const name = element.getAttribute('aria-label') ?? '';
    const visible = paintedText(element);
    expect(name, 'element must carry an aria-label').not.toBe('');
    expect(
        containsContiguously(words(name), words(visible)),
        `visible text "${visible}" must appear as words in accessible name "${name}"`,
    ).toBe(true);
}
