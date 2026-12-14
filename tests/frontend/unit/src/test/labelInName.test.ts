import { afterEach, describe, expect, it } from 'vitest';

import { expectLabelInName } from '@test/labelInName';

function button(name: string, innerHTML: string): HTMLButtonElement {
    const element = document.createElement('button');
    element.setAttribute('aria-label', name);
    element.innerHTML = innerHTML;
    document.body.append(element);
    return element;
}

afterEach(() => {
    document.body.replaceChildren();
});

describe('expectLabelInName', () => {
    it('accepts visible words that appear in order in the name', () => {
        expect(() => expectLabelInName(button('Open issues: 8', 'Open issues <span>8</span>'))).not.toThrow();
    });

    it('keeps Czech words with diacritics whole', () => {
        expect(() => expectLabelInName(
            button('Oznámení, více než 9 nepřečtených', '<span>více než 9</span>'),
        )).not.toThrow();
        expect(() => expectLabelInName(button('Výpadek dodavatele', 'Výpadek'))).not.toThrow();
    });

    it('rejects a fragment of a word, even next to a diacritic', () => {
        expect(() => expectLabelInName(button('Výpadek dodavatele', 'padek'))).toThrow();
        expect(() => expectLabelInName(button('Oznámení, více než 9 nepřečtených', 'meni'))).toThrow();
    });

    it('joins text nodes without separators, as axe does', () => {
        expect(() => expectLabelInName(button('Open: 8', 'Open<span>8</span>'))).toThrow();
    });

    it('ignores parenthetical text in the visible label and the name', () => {
        expect(() => expectLabelInName(button('Open issues', 'Open issues (12)'))).not.toThrow();
        expect(() => expectLabelInName(button('Open issues (overdue first)', 'Open issues'))).not.toThrow();
        expect(() => expectLabelInName(button('Issues', 'Open (12) issues'))).toThrow();
    });

    it('reads only text that is painted', () => {
        expect(() => expectLabelInName(button('Save', 'Save<span hidden>draft 3</span>'))).not.toThrow();
        expect(() => expectLabelInName(button('Save', 'Save<span style="display: none">draft 3</span>'))).not.toThrow();
        expect(() => expectLabelInName(button('Save', 'Save<span style="visibility: hidden">draft 3</span>'))).not.toThrow();
        expect(() => expectLabelInName(button('Save', 'Save <span class="sr-only">draft 3</span>'))).not.toThrow();
    });

    it('still counts painted text that is hidden from assistive technology', () => {
        expect(() => expectLabelInName(button('Notifications', '<span aria-hidden="true">9+</span>'))).toThrow();
    });

    it('requires an aria-label', () => {
        const element = document.createElement('button');
        element.textContent = 'Save';
        expect(() => expectLabelInName(element)).toThrow(/aria-label/);
    });
});
