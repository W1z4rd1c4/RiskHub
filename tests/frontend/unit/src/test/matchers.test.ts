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

        expect(input).toHaveAccessibleDescription(containingText('Reason (required) is missing.'));
    });

    it('treats regular-expression syntax in the text literally', () => {
        const input = describedInput('Reason xrequiredx is missing');

        expect(input).not.toHaveAccessibleDescription(containingText('Reason (required) is missing.'));
        expect('a+b').toMatch(containingText('a+b'));
        expect('aab').not.toMatch(containingText('a+b'));
        expect('cost: $5.00 [net]').toMatch(containingText('$5.00 [net]'));
    });

    it('does not match text that is absent', () => {
        const input = describedInput('Something else entirely');

        expect(input).not.toHaveAccessibleDescription(containingText('Reason is missing'));
    });
});
