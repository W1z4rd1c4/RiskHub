import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';

import type PostCss from 'postcss';

export type ThemeTokens = ReadonlyMap<string, string>;
export type Hsl = [number, number, number];

/** Read the declarations for each exact selector, including grouped rules. */
export function readThemeBlocks(cssPath: string, css = readFileSync(cssPath, 'utf8')) {
    const postcss = createRequire(cssPath)('postcss') as typeof PostCss;
    const root = postcss.parse(css, { from: cssPath });
    const blocks = new Map<string, Map<string, string>>();
    root.walkRules((rule) => {
        for (const selector of rule.selectors) {
            for (const node of rule.nodes) {
                if (node.type !== 'decl' || !node.prop.startsWith('--')) continue;
                const block = blocks.get(selector) ?? new Map<string, string>();
                block.set(node.prop, node.value.trim());
                blocks.set(selector, block);
            }
        }
    });
    return (selector: string): ThemeTokens => {
        const block = blocks.get(selector);
        if (!block?.has('--success')) throw new Error(`No status-token block for "${selector}"`);
        return block;
    };
}

export function readHsl(block: ThemeTokens, token: string): Hsl {
    const value = block.get(`--${token}`);
    const match = value?.match(/^(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)%\s+(\d+(?:\.\d+)?)%$/);
    if (!match) throw new Error(`Missing or malformed --${token} in theme block`);
    return [Number(match[1]), Number(match[2]), Number(match[3])];
}
