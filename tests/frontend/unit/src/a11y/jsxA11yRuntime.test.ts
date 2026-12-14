import { Linter } from 'eslint';
import { describe, expect, it } from 'vitest';

// Flat ESM config sibling of the app (default export = the resolved config array).
import eslintConfig from '../../../../../frontend/eslint.config.js';

/**
 * ADR-013 (N4): the jsx-a11y rules must actually run on the installed ESLint
 * major, not just be configured. eslint-plugin-jsx-a11y 6.10.2 predates ESLint
 * 10 and is admitted through an npm `overrides` peer entry, so these seeded
 * violations prove the plugin's rules still report under the real config.
 */

type FlatConfigBlock = {
    plugins?: Record<string, unknown>;
    rules?: Record<string, unknown>;
};

function jsxA11yBlock(): FlatConfigBlock {
    const block = (eslintConfig as unknown as FlatConfigBlock[]).find(
        (candidate) => candidate.plugins?.['jsx-a11y'] !== undefined,
    );
    expect(block?.rules).toBeDefined();
    return block as FlatConfigBlock;
}

function lint(body: string): string[] {
    const block = jsxA11yBlock();
    const linter = new Linter({ configType: 'flat' });
    const messages = linter.verify(`export const Probe = (props) => (<main>${body}</main>);`, [
        {
            files: ['**/*.jsx'],
            languageOptions: { parserOptions: { ecmaFeatures: { jsx: true } } },
            plugins: block.plugins as Linter.Config['plugins'],
            rules: block.rules as Linter.RulesRecord,
        },
    ], 'probe.jsx');
    expect(messages.filter((message) => message.fatal)).toEqual([]);
    return messages.filter((message) => message.severity === 2).map((message) => message.ruleId ?? '');
}

describe('eslint.config.js — jsx-a11y rules execute on the installed ESLint', () => {
    it('reports an image without alternative text', () => {
        expect(lint('<img src="chart.png" />')).toContain('jsx-a11y/alt-text');
    });

    it('reports a mouse-only interactive div', () => {
        const rules = lint('<div onClick={props.onSelect}>Select</div>');
        expect(rules).toContain('jsx-a11y/click-events-have-key-events');
        expect(rules).toContain('jsx-a11y/no-static-element-interactions');
    });

    it('reports an anchor whose href is not a destination', () => {
        expect(lint('<a href="#">Open</a>')).toContain('jsx-a11y/anchor-is-valid');
    });

    it('reports an unknown aria attribute', () => {
        expect(lint('<span aria-labelled="x">Label</span>')).toContain('jsx-a11y/aria-props');
    });

    it('accepts the accessible equivalents', () => {
        expect(lint('<img src="chart.png" alt="Risk chart" /><a href="/risks">Open</a>')).toEqual([]);
    });
});
