import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import { readHsl, readThemeBlocks, type Hsl, type ThemeTokens } from '../../../e2e/helpers/themeTokens';

/**
 * FR-P1-3 — WCAG AA contrast acceptance test for the semantic status tokens
 * (FR-P1-1 / FR-P1-2, ADR-015, spec N20).
 *
 * Every semantic `bg`/`foreground` pair, including --destructive, MUST clear
 * 4.5:1 text contrast in each of the three themes (default `:root`,
 * `.theme-dark`, `.theme-light`). The 4.5:1 text floor subsumes the 3:1
 * graphical/UI floor from N20.
 *
 * Values are PARSED from index.css (and the Tailwind wiring from
 * tailwind.config.js) rather than hard-coded, so the test tracks the source of
 * truth and fails the moment a token drifts below AA.
 */

const WCAG_AA_TEXT = 4.5;
const WCAG_UI = 3;

const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), '../../../../..');
const cssPath = resolve(repoRoot, 'frontend/src/index.css');
const indexCss = readFileSync(cssPath, 'utf8');
const themeBlock = readThemeBlocks(cssPath, indexCss);
const tailwindConfig = readFileSync(resolve(repoRoot, 'frontend/tailwind.config.js'), 'utf8');

type Rgb = [number, number, number];

function hslToRgb([h, s, l]: Hsl): Rgb {
  const sat = s / 100;
  const lig = l / 100;
  const c = (1 - Math.abs(2 * lig - 1)) * sat;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = lig - c / 2;
  let base: Rgb;
  if (h < 60) base = [c, x, 0];
  else if (h < 120) base = [x, c, 0];
  else if (h < 180) base = [0, c, x];
  else if (h < 240) base = [0, x, c];
  else if (h < 300) base = [x, 0, c];
  else base = [c, 0, x];
  return [(base[0] + m) * 255, (base[1] + m) * 255, (base[2] + m) * 255];
}

/** WCAG relative luminance (sRGB). */
function relativeLuminance([r, g, b]: Rgb): number {
  const channel = (value: number): number => {
    const v = value / 255;
    return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

/** WCAG contrast ratio between two HSL colours. */
function contrastRatio(a: Hsl, b: Hsl): number {
  return contrastRatioRgb(hslToRgb(a), hslToRgb(b));
}

function contrastRatioRgb(a: Rgb, b: Rgb): number {
  const la = relativeLuminance(a);
  const lb = relativeLuminance(b);
  const [hi, lo] = la >= lb ? [la, lb] : [lb, la];
  return (hi + 0.05) / (lo + 0.05);
}

function composite(foreground: Hsl, background: Hsl, alpha: number): Rgb {
  const fg = hslToRgb(foreground);
  const bg = hslToRgb(background);
  return [
    fg[0] * alpha + bg[0] * (1 - alpha),
    fg[1] * alpha + bg[1] * (1 - alpha),
    fg[2] * alpha + bg[2] * (1 - alpha),
  ];
}

const THEMES = [
  { name: 'default (:root)', selector: ':root' },
  { name: 'dark (.theme-dark)', selector: '.theme-dark' },
  { name: 'light (.theme-light)', selector: '.theme-light' },
] as const;

const STATUS_TOKENS = ['destructive', 'success', 'warning', 'info'] as const;
const RISK_SCORE_BAND_TOKENS = ['destructive', 'severity-high', 'warning', 'info', 'success'] as const;

/*
 * UI-contract token families (audit 2026-09-30 §4.2, ADR-015 Addendum 1). Fill
 * tokens that carry text are tested as AA pairs; standalone text tokens at AA
 * against every text-bearing surface; graphical tokens (chart series) at 3:1.
 */
const FILL_PAIR_TOKENS = [
  'severity-high',
  'heat-0',
  'heat-1',
  'heat-2',
  'heat-3',
  'heat-4',
  'nav-active',
  'nav-badge',
  'badge-count',
] as const;
const HEAT_TOKENS = ['heat-0', 'heat-1', 'heat-2', 'heat-3', 'heat-4'] as const;
const CHART_TOKENS = ['chart-1', 'chart-2', 'chart-3', 'chart-4', 'chart-5', 'chart-6', 'chart-7', 'chart-8'] as const;
const TEXT_SURFACES = ['background', 'card', 'popover', 'glass'] as const;
const CHART_SURFACES = ['background', 'glass'] as const;
const NEW_TOKENS = [
  'tint',
  'overlay',
  'severity-high',
  'severity-high-foreground',
  'severity-high-text',
  ...CHART_TOKENS,
  ...HEAT_TOKENS.flatMap((token) => [token, `${token}-foreground`]),
  'nav-active',
  'nav-active-foreground',
  'nav-badge',
  'nav-badge-foreground',
  'badge-count',
  'badge-count-foreground',
] as const;

/** Parse a unitless numeric custom property (`--name: 0.7`) from a rule body. */
function readNumber(block: ThemeTokens, token: string): number {
  const value = block.get(`--${token}`);
  if (!value || !/^\d+(?:\.\d+)?$/.test(value)) throw new Error(`Missing or malformed --${token}`);
  return Number(value);
}

const SURFACE_TEXT_PAIRS = [
  ['background', 'foreground'],
  ['card', 'card-foreground'],
  ['popover', 'popover-foreground'],
  ['nested', 'nested-foreground'],
  ['glass', 'glass-foreground'],
  ['muted', 'muted-foreground'],
] as const;

const UI_AGAINST_BASE = ['input', 'icon-muted'] as const;

const cases = THEMES.flatMap(({ name, selector }) =>
  STATUS_TOKENS.map((token) => ({ theme: name, selector, token })),
);

describe('semantic status tokens — WCAG AA contrast (FR-P1-3, N20)', () => {
  it.each(THEMES)('documents contrast-safe surface/foreground pairs in $name', ({ selector, name }) => {
    const block = themeBlock(selector);

    for (const [surface, foreground] of SURFACE_TEXT_PAIRS) {
      const ratio = contrastRatio(readHsl(block, surface), readHsl(block, foreground));
      expect(
        ratio,
        `--${surface} vs --${foreground} @ ${name} = ${ratio.toFixed(2)}:1`,
      ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
    }
  });

  it.each(THEMES)('documents distinguishable control/icon semantics in $name', ({ selector, name }) => {
    const block = themeBlock(selector);

    expect(block.has('--border'), '--border').toBe(true);

    for (const token of UI_AGAINST_BASE) {
      const ratio = contrastRatio(readHsl(block, token), readHsl(block, 'background'));
      expect(
        ratio,
        `--${token} vs --background @ ${name} = ${ratio.toFixed(2)}:1`,
      ).toBeGreaterThanOrEqual(WCAG_UI);
    }
  });

  it.each(THEMES)('accent fill and standalone accent text are readable in $name', ({ selector, name }) => {
    const block = themeBlock(selector);
    const accentFillRatio = contrastRatio(readHsl(block, 'accent'), readHsl(block, 'accent-foreground'));
    const accentHoverRatio = contrastRatio(readHsl(block, 'accent-hover'), readHsl(block, 'accent-foreground'));
    const accentTextRatio = contrastRatio(readHsl(block, 'accent-text'), readHsl(block, 'background'));

    expect(
      accentFillRatio,
      `--accent vs --accent-foreground @ ${name} = ${accentFillRatio.toFixed(2)}:1`,
    ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
    expect(
      accentHoverRatio,
      `--accent-hover vs --accent-foreground @ ${name} = ${accentHoverRatio.toFixed(2)}:1`,
    ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
    expect(
      accentTextRatio,
      `--accent-text vs --background @ ${name} = ${accentTextRatio.toFixed(2)}:1`,
    ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
  });

  it.each(THEMES)('focus ring is distinguishable from the $name background', ({ selector, name }) => {
    const block = themeBlock(selector);
    const ratio = contrastRatio(readHsl(block, 'ring'), readHsl(block, 'background'));
    expect(ratio, `--ring vs --background @ ${name} = ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(WCAG_UI);
  });

  it.each(cases)('$token bg/fg pair clears AA text contrast in $theme', ({ selector, token, theme }) => {
    const block = themeBlock(selector);
    const bg = readHsl(block, token);
    const fg = readHsl(block, `${token}-foreground`);
    const ratio = contrastRatio(bg, fg);
    expect(
      ratio,
      `--${token} vs --${token}-foreground @ ${theme} = ${ratio.toFixed(2)}:1`,
    ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
  });

  it('defines every semantic status token (+foreground) in every theme', () => {
    for (const { selector } of THEMES) {
      const block = themeBlock(selector);
      for (const token of STATUS_TOKENS) {
        expect(block.has(`--${token}`), `--${token}`).toBe(true);
        expect(block.has(`--${token}-foreground`), `--${token}-foreground`).toBe(true);
      }
    }
  });

  it('keeps --destructive as the canonical danger token (no rename, no danger token)', () => {
    expect(themeBlock(':root').has('--destructive')).toBe(true);
    expect(indexCss).not.toContain('--danger:');
  });

  it.each(THEMES)('destructive text clears AA against the $name background', ({ selector, name }) => {
    const block = themeBlock(selector);
    const ratio = contrastRatio(readHsl(block, 'destructive'), readHsl(block, 'background'));
    expect(ratio, `text-destructive @ ${name} = ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
  });

  it.each(THEMES)('success-text clears AA against the $name background', ({ selector, name }) => {
    const block = themeBlock(selector);
    const ratio = contrastRatio(readHsl(block, 'success-text'), readHsl(block, 'background'));
    expect(ratio, `text-success-text @ ${name} = ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
  });

  it('defines --success-text in every theme and wires it into Tailwind', () => {
    for (const { selector } of THEMES) {
      expect(themeBlock(selector).has('--success-text'), '--success-text').toBe(true);
    }
    expect(tailwindConfig).toContain('hsl(var(--success-text))');
  });

  it.each(THEMES)('warning-text clears AA against the $name background', ({ selector, name }) => {
    const block = themeBlock(selector);
    const ratio = contrastRatio(readHsl(block, 'warning-text'), readHsl(block, 'background'));
    expect(ratio, `text-warning-text @ ${name} = ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
  });

  it.each(THEMES)('warning-text clears AA against a 40% warning tint in $name', ({ selector, name }) => {
    const block = themeBlock(selector);
    const warningTint = composite(readHsl(block, 'warning'), readHsl(block, 'background'), 0.4);
    const ratio = contrastRatioRgb(hslToRgb(readHsl(block, 'warning-text')), warningTint);
    expect(
      ratio,
      `text-warning-text on bg-warning/40 @ ${name} = ${ratio.toFixed(2)}:1`,
    ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
  });

  it.each(THEMES)('selected risk score foreground clears AA against every 40% band tint in $name', ({ selector, name }) => {
    const block = themeBlock(selector);
    const foreground = hslToRgb(readHsl(block, 'foreground'));

    for (const token of RISK_SCORE_BAND_TOKENS) {
      const bandTint = composite(readHsl(block, token), readHsl(block, 'background'), 0.4);
      const ratio = contrastRatioRgb(foreground, bandTint);
      expect(
        ratio,
        `text-foreground on bg-${token}/40 @ ${name} = ${ratio.toFixed(2)}:1`,
      ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
    }
  });

  it('defines --warning-text in every theme and wires it into Tailwind', () => {
    for (const { selector } of THEMES) {
      expect(themeBlock(selector).has('--warning-text'), '--warning-text').toBe(true);
    }
    expect(tailwindConfig).toContain('hsl(var(--warning-text))');
  });

  it.each(THEMES)('90% status button hover fills clear AA against their foreground across surfaces in $name', ({ selector, name }) => {
    const block = themeBlock(selector);
    for (const token of STATUS_TOKENS) {
      const fg = hslToRgb(readHsl(block, `${token}-foreground`));
      for (const surface of ['background', 'card', 'popover', 'glass', 'nested'] as const) {
        const hoverFill = composite(readHsl(block, token), readHsl(block, surface), 0.9);
        const ratio = contrastRatioRgb(hoverFill, fg);
        expect(ratio, `hover:bg-${token}/90 over --${surface} @ ${name} = ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
      }
    }
  });

  it.each(THEMES)('matrix-cell 60% hover fills clear AA against --foreground across surfaces in $name', ({ selector, name }) => {
    const block = themeBlock(selector);
    const foreground = hslToRgb(readHsl(block, 'foreground'));
    const matrixSurfaces = ['background', 'card', 'popover', 'glass', 'nested'] as const;
    const matrixTokens = [...RISK_SCORE_BAND_TOKENS, 'accent'] as const;

    for (const surface of matrixSurfaces) {
      for (const token of matrixTokens) {
        const hoverFill = composite(readHsl(block, token), readHsl(block, surface), 0.6);
        const ratio = contrastRatioRgb(foreground, hoverFill);
        expect(
          ratio,
          `text-foreground on hover:bg-${token}/60 over --${surface} @ ${name} = ${ratio.toFixed(2)}:1`,
        ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
      }
      const neutralHover = composite(readHsl(block, 'muted-foreground'), readHsl(block, surface), 0.3);
      const neutralRatio = contrastRatioRgb(foreground, neutralHover);
      expect(
        neutralRatio,
        `text-foreground on hover:bg-muted-foreground/30 over --${surface} @ ${name} = ${neutralRatio.toFixed(2)}:1`,
      ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
    }
  });

  it.each(THEMES)('interactive hover surfaces and tinted action hovers clear AA across surfaces in $name', ({ selector, name }) => {
    const block = themeBlock(selector);
    const surfaces = ['background', 'card', 'popover', 'glass', 'nested'] as const;

    for (const textToken of [
      'foreground',
      'glass-foreground',
      'muted-foreground',
      'accent-text',
      'destructive',
      'success-text',
      'warning-text',
      'severity-high-text',
    ] as const) {
      const ratio = contrastRatio(readHsl(block, textToken), readHsl(block, 'glass-hover'));
      expect(ratio, `--${textToken} on --glass-hover @ ${name} = ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
    }

    for (const surface of surfaces) {
      const hoverChecks: ReadonlyArray<[string, string, string, number]> = [
        ['success-text', 'success', 'hover:bg-success/20', 0.2],
        ['destructive', 'destructive', 'hover:bg-destructive/20', 0.2],
        ['accent-text', 'accent', 'hover:bg-accent/30', 0.3],
        ['muted-foreground', 'input', 'hover:bg-input/60', 0.6],
        ['foreground', 'input', 'hover:bg-input/60', 0.6],
        ['foreground', 'tint', 'hover:bg-tint/10', 0.1],
        ['secondary-foreground', 'tint', 'hover:bg-tint/10', 0.1],
        ['muted-foreground', 'tint', 'hover:bg-tint/10', 0.1],
        ['accent-text', 'tint', 'hover:bg-tint/10', 0.1],
        ['destructive', 'tint', 'hover:bg-tint/10', 0.1],
        ['success-text', 'tint', 'hover:bg-tint/10', 0.1],
        ['severity-high-text', 'tint', 'hover:bg-tint/10', 0.1],
      ];
      for (const [fgToken, bgToken, label, alpha] of hoverChecks) {
        const hoverBg = composite(readHsl(block, bgToken), readHsl(block, surface), alpha);
        const ratio = contrastRatioRgb(hslToRgb(readHsl(block, fgToken)), hoverBg);
        expect(
          ratio,
          `--${fgToken} on ${label} over --${surface} @ ${name} = ${ratio.toFixed(2)}:1`,
        ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
      }
    }
  });

  it('uses the semantic --muted-foreground token for default input/textarea placeholders', () => {
    expect(indexCss).toMatch(/input::placeholder,\s*textarea::placeholder\s*\{[^}]*color:\s*hsl\(var\(--muted-foreground\)\);/);
    expect(indexCss).not.toContain('#9ca3af');
  });

  it('wires every semantic status token into Tailwind theme.extend.colors (FR-P1-2)', () => {
    for (const token of STATUS_TOKENS) {
      expect(tailwindConfig).toContain(`hsl(var(--${token}))`);
      expect(tailwindConfig).toContain(`hsl(var(--${token}-foreground))`);
    }
  });
});

describe('UI-contract token families — audit 2026-09-30 §4.2 / ADR-015 Addendum 1', () => {
  it('selects the riskhub block by both :root and the explicit .theme-riskhub class', () => {
    expect(indexCss).toMatch(/\.theme-riskhub,\s*:root\s*\{[^{}]*--success:/);
  });

  it('declares every new token family in every theme and wires it into Tailwind', () => {
    for (const { selector } of THEMES) {
      const block = themeBlock(selector);
      for (const token of NEW_TOKENS) {
        expect(block.has(`--${token}`), `--${token} @ ${selector}`).toBe(true);
      }
      expect(block.has('--overlay-alpha'), `--overlay-alpha @ ${selector}`).toBe(true);
    }
    for (const token of NEW_TOKENS.filter((name) => name !== 'overlay')) {
      expect(tailwindConfig).toContain(`hsl(var(--${token}))`);
    }
    expect(tailwindConfig).toContain('hsl(var(--overlay) / var(--overlay-alpha))');
  });

  it('keeps --tint pure white in riskhub and a neutral 75% grey in True Dark (D3 parity)', () => {
    // riskhub never remapped the white-alpha utilities, so tint/N must stay white/N there.
    expect(readHsl(themeBlock(':root'), 'tint'), ':root').toEqual([0, 0, 100]);
    // True Dark dimmed them with !important remaps (bg-white/5 → 3%, /10 → 5%); the remaps
    // were deleted at Phase 2.3 (O6) and the grey base reproduces their rendered colour.
    expect(readHsl(themeBlock('.theme-dark'), 'tint'), '.theme-dark').toEqual([0, 0, 75]);
    const light = themeBlock('.theme-light');
    expect(readHsl(light, 'tint'), 'light tint = navy foreground').toEqual(readHsl(light, 'foreground'));
  });

  it.each(THEMES)('gives the dialog overlay a real alpha in $name', ({ selector }) => {
    const alpha = readNumber(themeBlock(selector), 'overlay-alpha');
    expect(alpha).toBeGreaterThan(0);
    expect(alpha).toBeLessThanOrEqual(1);
  });

  it.each(THEMES)('every new fill token clears AA against its paired foreground in $name', ({ selector, name }) => {
    const block = themeBlock(selector);
    for (const token of FILL_PAIR_TOKENS) {
      const ratio = contrastRatio(readHsl(block, token), readHsl(block, `${token}-foreground`));
      expect(
        ratio,
        `--${token} vs --${token}-foreground @ ${name} = ${ratio.toFixed(2)}:1`,
      ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
    }
  });

  it.each(THEMES)('severity-high-text clears AA on every text surface and its soft badge in $name', ({ selector, name }) => {
    const block = themeBlock(selector);
    const text = readHsl(block, 'severity-high-text');
    for (const surface of TEXT_SURFACES) {
      const ratio = contrastRatio(text, readHsl(block, surface));
      expect(ratio, `text-severity-high-text on --${surface} @ ${name} = ${ratio.toFixed(2)}:1`)
        .toBeGreaterThanOrEqual(WCAG_AA_TEXT);
      const softBadge = composite(readHsl(block, 'severity-high'), readHsl(block, surface), 0.1);
      const softRatio = contrastRatioRgb(hslToRgb(text), softBadge);
      expect(
        softRatio,
        `text-severity-high-text on bg-severity-high/10 over --${surface} @ ${name} = ${softRatio.toFixed(2)}:1`,
      ).toBeGreaterThanOrEqual(WCAG_AA_TEXT);
    }
  });

  it.each(THEMES)('every chart series clears 3:1 against the chart surfaces in $name', ({ selector, name }) => {
    const block = themeBlock(selector);
    for (const token of CHART_TOKENS) {
      for (const surface of CHART_SURFACES) {
        const ratio = contrastRatio(readHsl(block, token), readHsl(block, surface));
        expect(ratio, `--${token} vs --${surface} @ ${name} = ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(WCAG_UI);
      }
    }
  });

  it.each(THEMES)('heat scale is sequential: heat-0 to heat-4 move monotonically toward --destructive in $name', ({ selector, name }) => {
    const block = themeBlock(selector);
    const luminances = HEAT_TOKENS.map((token) => relativeLuminance(hslToRgb(readHsl(block, token))));
    const steps = luminances.slice(1).map((value, index) => Math.sign(value - (luminances[index] ?? value)));
    expect(new Set(steps).size, `heat luminance ${luminances.map((l) => l.toFixed(3)).join(' → ')} @ ${name}`).toBe(1);
    expect(steps[0], `heat steps must not repeat a luminance @ ${name}`).not.toBe(0);
    expect(readHsl(block, 'heat-4'), `heat-4 = --destructive @ ${name}`).toEqual(readHsl(block, 'destructive'));
  });
});
