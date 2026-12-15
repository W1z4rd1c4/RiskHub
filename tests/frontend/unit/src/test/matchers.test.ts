import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { containingText } from '@test/matchers';

function describedInput(description: string): HTMLInputElement {
    const input = document.createElement('input');
    const hint = document.createElement('p');
    hint.id = 'hint';
    hint.textContent = description;
    input.setAttribute('aria-describedby', 'hint');
    document.body.append(input, hint);
    return input;
}

afterEach(() => {
    document.body.replaceChildren();
});

describe('containingText', () => {
    it('matches the text anywhere inside a longer accessible description', () => {
        const input = describedInput('Field help. Reason (required) is missing. Try again?');

        expect(screen.getByRole('textbox', { description: containingText('Reason (required) is missing.') })).toBe(input);
    });

    it('treats regular-expression syntax in the text literally', () => {
        const input = describedInput('Reason xrequiredx is missing');

        expect(screen.queryByRole('textbox', { description: containingText('Reason (required) is missing.') })).not.toBe(input);
        expect(containingText('a+b')('a+b')).toBe(true);
        expect(containingText('a+b')('aab')).toBe(false);
        expect(containingText('$5.00 [net]')('cost: $5.00 [net]')).toBe(true);
    });

    it('does not match text that is absent', () => {
        const input = describedInput('Something else entirely');

        expect(screen.queryByRole('textbox', { description: containingText('Reason is missing') })).not.toBe(input);
    });
});
