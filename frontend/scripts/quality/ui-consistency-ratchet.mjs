#!/usr/bin/env node
/**
 * G-RATCHET (D15): UI-consistency regression ratchet.
 *
 * Counts design-system debt patterns per (pattern, file) across `src/**`.
 *
 * - Hard-zero patterns (`hardZero: true`, audit §5.5 phase exit / §5.6 item 4.5): every match
 *   fails. They have no baseline tolerance and never appear in the baseline file.
 * - Allowlisted patterns keep a per-file count in the committed `ui-consistency-baseline.json`,
 *   but only for the files their `allowlist` names with a reason; a match anywhere else fails,
 *   and an allowlisted file may not exceed its baseline count. `--update-baseline` rewrites the
 *   baseline only when no count increased, unless `--force` is passed (reserved for pure file
 *   moves/renames, which reviewers verify via the totals).
 *
 * ESLint suppressions and inline disables are forbidden in this repository (ADR-013), so the
 * ratchet is a standalone script rather than an eslint-suppressions baseline.
 */
import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const BASELINE_VERSION = 1;
export const BASELINE_FILENAME = 'ui-consistency-baseline.json';
export const UPDATE_COMMAND = 'npm run quality:ui-ratchet -- --update-baseline';

const SOURCE_FILE_RE = /\.(?:ts|tsx)$/;
const CSS_FILE_RE = /\.css$/;
const TEST_FILE_RE = /\.(?:test|spec)\.(?:ts|tsx)$/;
const TEST_PATH_RE = /(?:^|\/)(?:__tests__|test)\//;
const UI_PRIMITIVES_RE = /^src\/components\/ui\//;
// The sanctioned table primitives (§4.13, D14): `components/ui/**` and SortableTable itself.
const TABLE_PRIMITIVES_RE = /^src\/components\/(?:ui\/|tables\/SortableTable\.tsx$)/;
// An element name optionally reached through a namespace such as `motion.button` / `m.button`.
const MEMBER = '(?:[A-Za-z_$][\\w$]*\\.)?';
// `motion.create('button')` / legacy `motion('button')` build the same raw element.
const motionFactory = (tags) => `\\bmotion(?:\\.create)?\\(\\s*["'\`](?:${tags})["'\`]`;
// #191 motion-delay: a Framer timing key (`delay`, `delayChildren`, `staggerChildren`, optionally
// quoted) in object-key or shorthand position (after `{` or `,`, across whitespace and comments),
// counted only in files that import Framer Motion (`fileFilter`). Any such object counts: the
// `transition` prop, a variant, a constant, a `useMemo` result or an imperative `animate()` option.
// Cheap type exclusions: optional fields (`delay?:`) and primitive-typed fields (`delay: number`).
// Known limits, both accepted: a call argument written between commas (`f(a, delay, b)`) and a
// destructured `{ delay }` in a Framer file are counted (false positives); a transition object kept
// in a module that does not import Framer Motion is not counted (false negative).
const FRAMER_IMPORT_RE = /^\s*(?:import|export)\b[^;]*?\bfrom\s*["'](?:framer-motion|motion\/react)(?:[/-][\w/-]*)?["']/m;
const KEY_LEAD = String.raw`(?<=[{,](?:\s|\/\/[^\n]*\n|\/\*[\s\S]*?\*\/)*)`;
const MOTION_DELAY_RE = new RegExp(
  String.raw`${KEY_LEAD}(["']?)(?:delay|delayChildren|staggerChildren)\1` +
    String.raw`(?=\s*(?:[,}]|:(?!\s*(?:number|string|boolean)\b)))`,
  'g',
);
// #191 motion-duration (C2-S2): a numeric `duration` literal (optionally quoted key, in object-key
// position like MOTION_DELAY_RE) in a Framer file outside `lib/motion.ts`. Framer timing comes from
// the named transitions (`useMotionTransition`, `INSTANT_TRANSITION`), so reduced motion removes it.
// Known limits, accepted: a duration computed into a variable, and a transition object kept in a
// module that does not import Framer Motion (e.g. props passed to `MotionCard`), are not counted.
const MOTION_DURATION_RE = new RegExp(String.raw`${KEY_LEAD}(["']?)duration\1\s*:\s*[-+]?\.?\d`, 'g');
// #187 segmented-adhoc: an opening `<Button …>` tag that is pressed (`aria-pressed=`, or an
// `'aria-pressed':` key in a `{...{ … }}` spread) and swaps in its look by state itself:
// - any `variant={…}` ternary (`on ? 'accent' : 'ghost'`, a tone such as `on ? 'success' :
//   'outline'`, `on ? SELECTED_VARIANT : IDLE`), or a `variant={variantFor(on)}` call;
// - a solid accent / foreground / primary fill class chosen by `?`, `:` or `&&`, or keyed by a
//   `cn({ 'bg-accent': on })` object, anywhere in the tag's `{…}` groups;
// - a ternary inside the `className={…}` expression with an opaque branch (an identifier, member
//   or call such as `isPressed ? level.color : '…'`), whose classes cannot be inspected.
// Tints (`bg-accent/10`) and other literal tokens are not fills, `?.` / `??` are not ternaries, and
// `undefined` / `null` / `true` / `false` are not opaque branches.
// The tag is scanned as balanced `{…}` groups (up to three levels) and quoted strings, so a `>`
// inside an attribute (`aria-pressed={n > 0}`, `=>`) does not end it, and a class string after the
// tag is never read. Known limits (not counted): a variant or class computed into a variable
// before the tag, a `cva` recipe, a wrapper component around `Button`, and a `className` ternary
// between two literal class strings that are not solid fills (a tint chosen by state).
const BRACES_1 = '\\{[^{}]*\\}';
const BRACES_2 = `\\{(?:[^{}]|${BRACES_1})*\\}`;
const BRACES_3 = `\\{(?:[^{}]|${BRACES_2})*\\}`;
const TAG_PART = `(?:${BRACES_3}|"[^"]*"|'[^']*'|[^>{}"'])`;
const INSIDE_BRACES = `\\{(?:[^{}]|${BRACES_2})*?(?:\\{(?:[^{}]|${BRACES_1})*?(?:\\{[^{}]*?)?)?`;
const SELECTED_FILL = `(?<=["'\`\\s])bg-(?:accent|foreground|primary)(?![\\w/-])`;
// A conditional `?` that is neither optional chaining (`?.`) nor nullish coalescing (`??`).
const TERNARY = '(?<!\\?)\\?(?![?.])';
const STRING_LITERAL = `(?:"[^"]*"|'[^']*'|\`[^\`]*\`)`;
const OPAQUE_BRANCH = '(?!(?:undefined|null|true|false)\\b)[A-Za-z_$][\\w$.]*';
const SELECTED_LOOK =
  `\\bvariant=\\{[^{}]*${TERNARY}|\\bvariant=\\{\\s*[A-Za-z_$][\\w$.]*\\(|` +
  `${INSIDE_BRACES}(?:(?:\\?|:|&&)\\s*["'\`][^"'\`]*${SELECTED_FILL}|["'\`][^"'\`]*${SELECTED_FILL}[^"'\`]*["'\`]\\s*:)|` +
  `\\bclassName=${INSIDE_BRACES}${TERNARY}\\s*(?:${OPAQUE_BRANCH}|${STRING_LITERAL}\\s*:\\s*${OPAQUE_BRANCH})`;
const PRESSED = `\\baria-pressed=|\\{\\s*\\.\\.\\.\\s*\\{[^{}]*["']aria-pressed["']\\s*:`;
const SEGMENTED_ADHOC_RE = new RegExp(
  `<${MEMBER}Button\\b(?=${TAG_PART}*?(?:${PRESSED}))(?=${TAG_PART}*?(?:${SELECTED_LOOK}))`,
  'g',
);
// R2-S2 time-eyebrow: an opening `<time …>` tag whose own attributes (top-level string or a
// balanced `{…}` group, scanned like the Button tag above) carry `.text-eyebrow`.
const TIME_EYEBROW_RE = new RegExp(
  `<${MEMBER}time\\b(?=${TAG_PART}*?(?:${INSIDE_BRACES}|["'\`][^"'\`]*?)?(?<![\\w-])text-eyebrow(?![\\w-]))`,
  'g',
);
// One class-like token inside an opening tag's own attributes: a top-level string, or a string inside a
// balanced `{…}` group (scanned like TIME_EYEBROW_RE), so the same token on a sibling or child is not read.
const tagHasToken = (token) =>
  `(?=${TAG_PART}*?(?:${INSIDE_BRACES}|["'\`][^"'\`]*?)?(?<![\\w-])${token}(?![\\w-]))`;
// #185 heading-eyebrow (hard zero): a heading drawn as an eyebrow or an eyebrow look-alike. Counted:
// an opening `<h1>`–`<h6>` (incl. `motion.h3`), `CardTitle`, or any element with `role="heading"`,
// whose own attributes carry `.text-eyebrow` or the `uppercase` utility (the hand-rolled
// `text-xs font-semibold uppercase tracking-wider` caption). A heading names the content below it and
// takes the section (`h2`) or card / subsection (`h3`+) title role in sentence case; the 11px
// uppercase eyebrow is a caption (`p`, `span`, read-only `dt`), never a heading.
// Known limits (not counted): a class string kept in a constant or computed before the tag, and a
// heading level chosen at runtime through a component variable (`<Heading className=…>`).
const HEADING_LOOK = '(?:text-eyebrow|(?:[a-z-]+:)*uppercase)';
const HEADING_EYEBROW_RE = new RegExp(
  `<${MEMBER}(?:h[1-6]|CardTitle)\\b${tagHasToken(HEADING_LOOK)}` +
    `|<${MEMBER}[A-Za-z][\\w]*\\b(?=${TAG_PART}*?\\brole=\\{?["'\`]heading["'\`])${tagHasToken(HEADING_LOOK)}`,
  'g',
);
// #188 card-padding-override (C1-S5): a card's padding is one named `padding` step (`none` p-0 ·
// `compact` p-4 · `default` p-6); a region that only shows a state renders the shared state primitive
// (`EmptyState` / `LoadingState` / `ErrorState`, whose `layout` owns the footprint) inside
// `<Card padding="none">`. Counted: a padding utility (`p-*`, `px-*`, `py-*`, `pt-*` …, with variants or
// an arbitrary value) on the opening `<Card>` / `<MotionCard>` tag, and a padding utility in a string
// that follows a `cardClassName(…)` call inside the same call or expression (`cn(cardClassName(),
// 'py-16')`, `cn(on ? cardClassName() : undefined, 'py-12')`). Known limits (not counted): a padding
// class kept in a constant or passed through a wrapper component's prop.
const PADDING_UTILITY = String.raw`(?:[a-z-]+:)*p[xytrblse]?-(?:[\d.]+|px|\[[^\]\s]+\])`;
const CARD_PADDING_OVERRIDE_RE = new RegExp(
  `<${MEMBER}(?:Motion)?Card\\b${tagHasToken(PADDING_UTILITY)}` +
    `|\\bcardClassName\\((?:[^()]|\\([^()]*\\))*\\)` +
    `(?=(?:[^;(){}<>"'\`]|\\([^()]*\\)|"[^"]*"|'[^']*')*?["'\`][^"'\`]*?(?<![\\w-])${PADDING_UTILITY}(?![\\w-]))`,
  'g',
);
// #185 / #188 card-header-spacing: `CardHeader` owns the gap to the card body (16px, or `divider`);
// callers add no margin, padding or `border-b` to it (ui README "Card header spacing"). Counted: a
// margin (`m-*`, `mb-*`, `-mt-*` …) or padding utility, or `border-b`, on the opening `<CardHeader>` tag.
const SPACING_UTILITY = String.raw`(?:[a-z-]+:)*(?:-?m[xytrblse]?-(?:[\d.]+|px|auto|\[[^\]\s]+\])|p[xytrblse]?-(?:[\d.]+|px|\[[^\]\s]+\])|border-b(?:-[\d]+)?)`;
const CARD_HEADER_SPACING_RE = new RegExp(`<${MEMBER}CardHeader\\b${tagHasToken(SPACING_UTILITY)}`, 'g');
const PALETTE =
  'slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose';

/**
 * Ratcheted patterns (audit 2026-09-30 §4.1 G-RATCHET table plus the D15 extras).
 * `kind: 'source'` scans src/**\/*.{ts,tsx}; `kind: 'css'` scans src/**\/*.css.
 * `exclude` skips the sanctioned primitive implementations for element bans.
 * `lineFilter` counts a match only on lines that also match the filter.
 * `fileFilter` counts a pattern only in files whose whole content matches the filter.
 * `hardZero` patterns fail on any match; the others name each tolerated file in `allowlist`
 * with the reason it may keep its (baselined) matches.
 */
export const PATTERNS = [
  {
    id: 'text-white',
    kind: 'source',
    regex: /(?<![\w-])(?:[a-z-]+:)*text-white(?![\w/-])/g,
    covers: 'DS-01',
  },
  {
    id: 'raw-palette',
    kind: 'source',
    regex: new RegExp(
      `(?<![\\w-])(?:[a-z-]+:)*(?:bg|text|border|ring|from|to|via|fill|stroke|divide|outline|shadow|placeholder|decoration|accent|caret)-(?:${PALETTE})-\\d{2,3}\\b`,
      'g',
    ),
    covers: 'DS-03, DS-06',
  },
  {
    id: 'white-alpha',
    kind: 'source',
    regex: /(?<![\w-])(?:[a-z-]+:)*(?:bg|text|border|ring|divide|from|to|via|fill|stroke)-(?:white|black)\/[\w.[\]]+/g,
    covers: 'DS-22',
  },
  { id: 'micro-font', kind: 'source', regex: /text-\[(?:[0-9]|10)(?:\.\d+)?px\]/g, covers: 'DS-14' },
  {
    id: 'micro-font-inline',
    kind: 'source',
    // #190 (UIC-15, D6): a numeric inline font size below the 11px floor — a Recharts tick or
    // label object (`fontSize: 10`), an SVG/JSX prop (`fontSize={9}`) or a CSS-in-JS string
    // (`fontSize: '10px'`) — escapes `micro-font`, which only sees Tailwind classes. Chart
    // annotations take `CHART_ANNOTATION_FONT_SIZE` from the chart theme instead.
    regex: /\bfontSize["']?\s*(?::|=\{?)\s*['"`]?(?:[0-9]|10)(?:\.\d+)?(?:px)?(?![\w.%])/g,
    covers: 'DS-14, UIC-15 (#190)',
  },
  { id: 'font-black', kind: 'source', regex: /(?<![\w-])(?:[a-z-]+:)*font-black(?![\w-])/g, covers: 'DS-14 (D6)' },
  {
    id: 'arbitrary-color',
    kind: 'source',
    regex: /-\[[^\] "]*(?:#[0-9a-fA-F]{3}|rgba?\(|hsla?\()/g,
    covers: 'DS-24, PG-01',
  },
  {
    id: 'hex-literal',
    kind: 'source',
    regex: /['"`]#[0-9a-fA-F]{3,8}['"`]/g,
    covers: 'DS-05',
    allowlist: {
      'src/hooks/useRiskHubConfig.ts':
        'Risk-type colours are user-chosen stored data (DEFAULT_RISK_TYPE_COLOR and the offline fallback types), not UI colours.',
    },
  },
  { id: 'text-accent-as-text', kind: 'source', regex: /\btext-accent(?![\w-])/g, covers: 'DS-19' },
  { id: 'dark-variant', kind: 'source', regex: /(?<![\w-])dark:(?=[!a-z[-])/g, covers: 'DS-20' },
  { id: 'inline-style', kind: 'source', regex: /\bstyle=\{/g, covers: 'PG-01' },
  {
    id: 'raw-button',
    kind: 'source',
    // `<button>` and its bypasses: `<motion.button>`, `motion.create('button')`, `role="button"` and
    // an anchor with `onClick` but no `href` (look-aheads stay inside the opening tag).
    regex: new RegExp(
      [
        `<${MEMBER}button\\b`,
        motionFactory('button'),
        // A JSX attribute follows whitespace; a CSS selector string such as `[role="button"]` does not.
        `(?<=\\s)role=\\{?["'\`]button["'\`]`,
        `<${MEMBER}a\\b(?=(?:=>|[^>])*\\bonClick=)(?!(?:=>|[^>])*\\bhref=)`,
      ].join('|'),
      'g',
    ),
    exclude: UI_PRIMITIVES_RE,
    covers: 'DS-10',
  },
  {
    id: 'raw-text-input',
    kind: 'source',
    // The look-ahead stays inside the opening tag (an arrow `=>` is not its end) and accepts
    // `type="checkbox"` as well as `type={'checkbox'}`.
    regex: new RegExp(
      `<${MEMBER}(?:textarea|input)\\b(?!(?:=>|[^>])*\\btype=\\{?["'\`](?:checkbox|radio|hidden|range|color|file)["'\`])|${motionFactory('textarea|input')}`,
      'g',
    ),
    exclude: UI_PRIMITIVES_RE,
    covers: 'DS-02',
  },
  {
    id: 'raw-table',
    kind: 'source',
    regex: new RegExp(`<${MEMBER}table\\b|${motionFactory('table')}`, 'g'),
    exclude: TABLE_PRIMITIVES_RE,
    covers: 'DS-11',
  },
  { id: 'btn-classes', kind: 'source', regex: /\bbtn-(?:primary|secondary)\b/g, covers: 'DS-09, GAP-D-05' },
  { id: 'z-arbitrary', kind: 'source', regex: /\bz-\[\d+\]/g, covers: 'DS-27' },
  { id: 'transition-all', kind: 'source', regex: /(?<![\w-])(?:[a-z-]+:)*transition-all(?![\w-])/g, covers: 'DS-31' },
  {
    id: 'motion-delay',
    // #191 (UIC-17): Framer `delay` / `delayChildren` / `staggerChildren` timing keys hold
    // operational content behind staged entrance sequences after its data is ready; entrances
    // start together. Counted in Framer files only (see MOTION_DELAY_RE for the rule and limits).
    regex: MOTION_DELAY_RE,
    fileFilter: FRAMER_IMPORT_RE,
    kind: 'source',
    covers: 'UIC-17 (#191)',
  },
  {
    id: 'motion-duration',
    // #191 (C2-S2): numeric Framer `duration:` literals outside the motion vocabulary
    // (`src/lib/motion.ts`); counted in Framer files only (see MOTION_DURATION_RE).
    regex: MOTION_DURATION_RE,
    fileFilter: FRAMER_IMPORT_RE,
    exclude: /^src\/lib\/motion\.ts$/,
    kind: 'source',
    covers: 'UIC-17 (#191)',
  },
  {
    id: 'style-delay',
    // #191: the same staging through CSS: Tailwind `delay-*` utilities (with variants), arbitrary
    // `[transition-delay:…]` / `[animation-delay:…]` properties and `transitionDelay` /
    // `animationDelay` style keys.
    regex: /(?<![\w-])(?:[a-z-]+:)*delay-(?:\d+|\[[^\]\s]+\])(?![\w-])|\[(?:transition|animation)-delay:|\b(?:transitionDelay|animationDelay)\b/g,
    kind: 'source',
    covers: 'UIC-17 (#191)',
  },
  {
    id: 'css-delay',
    // #191: `transition-delay` / `animation-delay` declarations and `@apply delay-*` in stylesheets.
    regex: /(?<![\w-])(?:transition|animation)-delay\s*:|@apply\b[^;]*?(?<![\w-])delay-\d/g,
    kind: 'css',
    covers: 'UIC-17 (#191)',
  },
  { id: 'radius-offscale', kind: 'source', regex: /\brounded-(?:3xl|\[)/g, covers: 'DS-25' },
  {
    id: 'pill-inline',
    kind: 'source',
    regex: /px-(?:1\.5|2|2\.5) py-(?:0\.5|1)\b/g,
    // `(?![\w-])`, not `\b`: a word boundary never follows the `]` of `text-[10px]`.
    lineFilter: /text-(?:\[(?:8|9|10|11)px\]|xs)(?![\w-])/,
    covers: 'DS-13',
  },
  {
    id: 'spinner-adhoc',
    kind: 'source',
    regex: /\banimate-spin\b|\bborder-t-transparent\b/g,
    exclude: UI_PRIMITIVES_RE,
    covers: 'DS-17',
  },
  {
    id: 'segmented-adhoc',
    kind: 'source',
    // #187 / §4.12: a pressed `<Button>` whose selected look is swapped in locally instead of the
    // shared `SegmentedControl` (whose `aria-pressed:` recipe draws the selection). See
    // SEGMENTED_ADHOC_RE for the forms counted.
    regex: SEGMENTED_ADHOC_RE,
    exclude: UI_PRIMITIVES_RE,
    covers: 'DS-12, UIC-10 (#187)',
  },
  {
    id: 'time-eyebrow',
    // #181 / ui README typography roles: an operational timestamp is 12px sentence-case metadata,
    // never the 11px uppercase eyebrow (ADR-015 D6). See TIME_EYEBROW_RE.
    regex: TIME_EYEBROW_RE,
    kind: 'source',
    covers: '#181 criterion 3, ADR-015 D6',
  },
  {
    id: 'heading-eyebrow',
    // #185 / ui README typography roles: a heading drawn as an eyebrow or an uppercase look-alike,
    // hard zero everywhere (dialogs, dashboard, history and approval queues included). See
    // HEADING_EYEBROW_RE.
    regex: HEADING_EYEBROW_RE,
    kind: 'source',
    covers: '#185 criteria 3 and 6, ADR-015 D6',
  },
  {
    id: 'dialog-width-override',
    kind: 'source',
    // #189 / §4.11: a dialog's width comes from its purpose `size` (confirm / standard / wide /
    // workspace). `DialogShell` takes no `className`, so any `className` on it is a width (or
    // surface) override that bypasses the closed size set. The opening tag is scanned like the
    // Button tag above (balanced `{…}` groups and strings), so `=>` or `a > b` does not end it.
    regex: new RegExp(`<${MEMBER}DialogShell\\b(?=${TAG_PART}*?\\bclassName=)`, 'g'),
    exclude: UI_PRIMITIVES_RE,
    covers: 'UIC-13 (#189)',
  },
  {
    id: 'raw-glass-card',
    kind: 'source',
    // #188 / §4.10 D5: the card surface comes from `Card` (or `MotionCard` / `cardClassName()` for a
    // host that cannot be a Card), never from a hand-written `glass-card` class token in a className
    // string, `cn(...)` argument, ternary branch, constant or template literal. Lines are matched one
    // at a time: the token counts between quotes, backticks, whitespace or a line edge (so
    // `my-glass-card` and `glass-cards` do not), on any line that is not a comment line (`//`, `/*`,
    // `*`, `{/*`). Known limit: a trailing comment after code on the same line is counted (strict).
    // The `.glass-card` CSS rule is gone, so the token would also render unstyled.
    regex: /(?<=^|["'`\s])glass-card(?=["'`\s]|$)/g,
    lineFilter: /^(?!\s*(?:\/\/|\/\*|\*|\{\/\*))/,
    exclude: UI_PRIMITIVES_RE,
    covers: 'UIC-11 (#188)',
  },
  // #188 / #185 card composition (C1-S5): hard zero, see CARD_PADDING_OVERRIDE_RE and
  // CARD_HEADER_SPACING_RE.
  {
    id: 'card-padding-override',
    kind: 'source',
    regex: CARD_PADDING_OVERRIDE_RE,
    exclude: UI_PRIMITIVES_RE,
    covers: 'UIC-11 (#188)',
  },
  {
    id: 'card-header-spacing',
    kind: 'source',
    regex: CARD_HEADER_SPACING_RE,
    exclude: UI_PRIMITIVES_RE,
    covers: '#185 card header spacing, UIC-11 (#188)',
  },
  {
    id: 'important-css',
    kind: 'css',
    regex: /!important\b/g,
    covers: 'DS-05',
    allowlist: {
      'src/index.css':
        'The prefers-reduced-motion override must beat utility, keyframe and inline animation sources (audit §5.6 item 4.1: at most 4).',
    },
  },
].map((pattern) => ({ ...pattern, hardZero: !pattern.allowlist }));

export function isScannedPath(relPath) {
  if (TEST_FILE_RE.test(relPath) || TEST_PATH_RE.test(relPath)) return false;
  return SOURCE_FILE_RE.test(relPath) || CSS_FILE_RE.test(relPath);
}

function appliesTo(pattern, relPath) {
  const isCss = CSS_FILE_RE.test(relPath);
  if (pattern.kind === 'css' ? !isCss : isCss) return false;
  return !(pattern.exclude && pattern.exclude.test(relPath));
}

function countRegex(text, regex) {
  const flags = regex.flags.includes('g') ? regex.flags : `${regex.flags}g`;
  return [...text.matchAll(new RegExp(regex.source, flags))].length;
}

/** Number of matches of one pattern in one file's source (0 when the pattern does not apply). */
export function countPattern(pattern, relPath, source) {
  if (!appliesTo(pattern, relPath)) return 0;
  if (pattern.fileFilter && !new RegExp(pattern.fileFilter.source, pattern.fileFilter.flags.replace(/[gy]/g, '')).test(source)) {
    return 0;
  }
  if (!pattern.lineFilter) return countRegex(source, pattern.regex);
  return source
    .split('\n')
    .filter((line) => pattern.lineFilter.test(line))
    .reduce((sum, line) => sum + countRegex(line, pattern.regex), 0);
}

/**
 * Builds `{ [patternId]: { [relPath]: count } }` (zero counts omitted, keys sorted) from
 * an iterable of `{ path, source }` entries whose paths are relative to the frontend root.
 */
export function buildCounts(files, patterns = PATTERNS) {
  const counts = Object.fromEntries(patterns.map((pattern) => [pattern.id, {}]));
  const sortedFiles = [...files].sort((a, b) => a.path.localeCompare(b.path));
  for (const { path: relPath, source } of sortedFiles) {
    if (!isScannedPath(relPath)) continue;
    for (const pattern of patterns) {
      const count = countPattern(pattern, relPath, source);
      if (count > 0) counts[pattern.id][relPath] = count;
    }
  }
  return counts;
}

export function totalsOf(counts) {
  return Object.fromEntries(
    Object.entries(counts).map(([id, perFile]) => [id, Object.values(perFile).reduce((sum, n) => sum + n, 0)]),
  );
}

const patternById = (patterns) => new Map(patterns.map((pattern) => [pattern.id, pattern]));

/**
 * Compares baseline counts with current counts.
 * - `increases`: (pattern, file) counts above what is tolerated. A hard-zero pattern tolerates 0
 *   everywhere; an allowlisted pattern tolerates its baseline count in allowlisted files only
 *   (a file absent from the baseline, or outside the allowlist, counts as 0).
 * - `decreases`: counts below baseline (including files that no longer exist or are clean).
 * - `unbaselined`: allowlisted patterns that have no baseline entry yet (seed with --update-baseline).
 * - `retired`: baseline patterns that are hard-zero or no longer ratcheted (dropped on update).
 */
export function compareCounts(baselineCounts, currentCounts, patterns = PATTERNS) {
  const byId = patternById(patterns);
  const increases = [];
  const decreases = [];
  const unbaselined = [];
  const totals = {};

  for (const [patternId, current] of Object.entries(currentCounts)) {
    const pattern = byId.get(patternId);
    const hardZero = pattern?.hardZero ?? false;
    const baseline = hardZero ? {} : baselineCounts[patternId];
    if (!baseline) {
      unbaselined.push(patternId);
      continue;
    }
    const tolerated = (file) => (hardZero || !(pattern?.allowlist && file in pattern.allowlist) ? 0 : baseline[file] ?? 0);
    const files = new Set([...Object.keys(baseline), ...Object.keys(current)]);
    for (const file of [...files].sort()) {
      const before = tolerated(file);
      const after = current[file] ?? 0;
      if (after > before) increases.push({ pattern: patternId, file, before, after });
      if (after < before) decreases.push({ pattern: patternId, file, before, after });
    }
    totals[patternId] = {
      before: [...files].reduce((sum, file) => sum + tolerated(file), 0),
      after: Object.values(current).reduce((sum, n) => sum + n, 0),
    };
  }

  const retired = Object.keys(baselineCounts).filter((id) => !(id in currentCounts) || byId.get(id)?.hardZero);
  return { increases, decreases, unbaselined, retired, totals };
}

/** The baseline only records allowlisted (non-hard-zero) patterns; hard-zero entries are dropped. */
export function buildBaselineDocument(counts, patterns = PATTERNS) {
  const byId = patternById(patterns);
  const sortedCounts = Object.fromEntries(
    Object.keys(counts)
      .filter((id) => !byId.get(id)?.hardZero)
      .sort()
      .map((id) => [
        id,
        Object.fromEntries(Object.entries(counts[id]).sort(([a], [b]) => a.localeCompare(b))),
      ]),
  );
  return {
    version: BASELINE_VERSION,
    description:
      'G-RATCHET baseline (docs/audits/2026-09-30-frontend-ui-consistency-audit.md §4.1). Only allowlisted patterns are recorded (every other pattern is hard zero); counts may only go down; regenerate with `' +
      UPDATE_COMMAND +
      '`.',
    totals: totalsOf(sortedCounts),
    counts: sortedCounts,
  };
}

/**
 * Decides whether `--update-baseline` may rewrite the baseline. Increases are refused unless
 * `force` is set; new allowlisted patterns are seeded; hard-zero and retired patterns are dropped.
 */
export function planBaselineUpdate(baselineCounts, currentCounts, { force = false, patterns = PATTERNS } = {}) {
  const comparison = compareCounts(baselineCounts, currentCounts, patterns);
  if (comparison.increases.length > 0 && !force) {
    return { ok: false, comparison, document: null };
  }
  return { ok: true, comparison, document: buildBaselineDocument(currentCounts, patterns) };
}

function formatDelta(before, after) {
  const delta = after - before;
  return `${before} -> ${after} (${delta > 0 ? '+' : ''}${delta})`;
}

/** Concise, human-readable diff lines for a comparison. */
export function formatComparison(comparison, { maxRows = 40 } = {}) {
  const lines = [];
  const section = (title, rows) => {
    if (rows.length === 0) return;
    lines.push(`${title} (${rows.length}):`);
    for (const row of rows.slice(0, maxRows)) {
      lines.push(`  ${row.pattern.padEnd(20)} ${row.file}  ${formatDelta(row.before, row.after)}`);
    }
    if (rows.length > maxRows) lines.push(`  ... plus ${rows.length - maxRows} more`);
  };
  section('Increases', comparison.increases);
  section('Decreases', comparison.decreases);

  const changedTotals = Object.entries(comparison.totals).filter(([, t]) => t.before !== t.after);
  if (changedTotals.length > 0) {
    lines.push('Pattern totals:');
    for (const [id, t] of changedTotals) {
      lines.push(`  ${id.padEnd(20)} ${formatDelta(t.before, t.after)}`);
    }
  }
  if (comparison.unbaselined.length > 0) {
    lines.push(`Allowlisted patterns without a baseline: ${comparison.unbaselined.join(', ')}`);
  }
  if (comparison.retired.length > 0) {
    lines.push(`Baseline entries to drop (hard-zero or retired patterns): ${comparison.retired.join(', ')}`);
  }
  return lines;
}

function collectFiles(frontendRoot) {
  const srcRoot = join(frontendRoot, 'src');
  const files = [];
  const walk = (absDir, relDir) => {
    for (const entry of readdirSync(absDir, { withFileTypes: true })) {
      const relPath = `${relDir}/${entry.name}`;
      const absPath = join(absDir, entry.name);
      if (entry.isDirectory()) {
        walk(absPath, relPath);
      } else if (entry.isFile() && isScannedPath(relPath)) {
        files.push({ path: relPath, source: readFileSync(absPath, 'utf8') });
      }
    }
  };
  walk(srcRoot, 'src');
  return files;
}

function parseArgs(argv) {
  const rootArg = argv.find((arg) => arg.startsWith('--root='));
  return {
    update: argv.includes('--update-baseline'),
    force: argv.includes('--force'),
    root: rootArg ? rootArg.slice('--root='.length) : null,
  };
}

function resolveFrontendRoot(rootArg) {
  if (rootArg) return resolve(process.cwd(), rootArg);
  return resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
}

function loadBaseline(baselinePath) {
  if (!existsSync(baselinePath)) return null;
  const parsed = JSON.parse(readFileSync(baselinePath, 'utf8'));
  if (parsed.version !== BASELINE_VERSION || typeof parsed.counts !== 'object' || parsed.counts === null) {
    throw new Error(`${BASELINE_FILENAME} has an unsupported shape (expected version ${BASELINE_VERSION} with counts)`);
  }
  return parsed.counts;
}

export function main(argv = process.argv.slice(2)) {
  const args = parseArgs(argv);
  const frontendRoot = resolveFrontendRoot(args.root);
  const baselinePath = join(frontendRoot, 'scripts', 'quality', BASELINE_FILENAME);
  const files = collectFiles(frontendRoot);
  const currentCounts = buildCounts(files);
  const baselineCounts = loadBaseline(baselinePath);

  if (args.update) {
    const plan = planBaselineUpdate(baselineCounts ?? {}, currentCounts, { force: args.force });
    for (const line of formatComparison(plan.comparison)) console.log(line);
    if (!plan.ok) {
      console.error(
        'UI consistency ratchet: refusing to raise the baseline. Fix the increases above, or pass --force only for pure file moves/renames.',
      );
      return 1;
    }
    writeFileSync(baselinePath, `${JSON.stringify(plan.document, null, 2)}\n`, 'utf8');
    console.log(`UI consistency ratchet: baseline written (${files.length} files scanned).`);
    return 0;
  }

  if (!baselineCounts) {
    console.error(`UI consistency ratchet: missing ${BASELINE_FILENAME}. Seed it with \`${UPDATE_COMMAND}\`.`);
    return 1;
  }

  const comparison = compareCounts(baselineCounts, currentCounts);
  const failed = comparison.increases.length > 0 || comparison.unbaselined.length > 0;
  const report = formatComparison(comparison);
  const total = Object.values(totalsOf(currentCounts)).reduce((sum, n) => sum + n, 0);

  if (failed) {
    console.error(`UI consistency ratchet: FAIL (${files.length} files, ${PATTERNS.length} patterns)`);
    for (const line of report) console.error(line);
    console.error(
      'Hard-zero patterns allow no match; allowlisted patterns may only go down (audit §4.1 G-RATCHET, §5.6). Use design-system tokens/primitives instead of the flagged pattern.',
    );
    return 1;
  }

  console.log(
    `UI consistency ratchet: PASS (${files.length} files, ${PATTERNS.length} patterns, ${total} ratcheted matches)`,
  );
  for (const line of report) console.log(line);
  if (comparison.decreases.length > 0 || comparison.retired.length > 0) {
    console.log(`Lock in the lower counts with \`${UPDATE_COMMAND}\`.`);
  }
  return 0;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    process.exitCode = main();
  } catch (error) {
    console.error('ui-consistency-ratchet failed:', error);
    process.exitCode = 1;
  }
}
