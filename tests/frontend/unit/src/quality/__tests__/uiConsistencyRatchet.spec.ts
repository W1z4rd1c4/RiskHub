import { describe, expect, it } from 'vitest';

import {
  PATTERNS,
  buildCounts,
  compareCounts,
  countPattern,
  formatComparison,
  isScannedPath,
  planBaselineUpdate,
} from '../../../../../../frontend/scripts/quality/ui-consistency-ratchet.mjs';

type Pattern = (typeof PATTERNS)[number];

function pattern(id: string): Pattern {
  const found = PATTERNS.find((entry: Pattern) => entry.id === id);
  if (!found) throw new Error(`unknown pattern ${id}`);
  return found;
}

const count = (id: string, source: string, file = 'src/pages/Probe.tsx') => {
  const result: unknown = countPattern(pattern(id), file, source);
  if (typeof result !== 'number') throw new Error('Pattern counts must be numeric');
  return result;
};

describe('ui-consistency-ratchet patterns', () => {
  it('counts text-white with variants but not alpha or derived tokens', () => {
    expect(count('text-white', 'className="text-white hover:text-white group-hover:text-white"')).toBe(3);
    expect(count('text-white', 'className="text-white/80 text-white-ish bg-white"')).toBe(0);
  });

  it('counts raw palette colours and white/black alpha utilities', () => {
    expect(count('raw-palette', 'className="bg-slate-900 hover:text-rose-400 border-emerald-500/20"')).toBe(3);
    expect(count('raw-palette', 'className="bg-destructive text-success-text"')).toBe(0);
    expect(count('white-alpha', 'className="bg-white/5 border-white/10 divide-white/[0.06] text-black/50"')).toBe(4);
    expect(count('white-alpha', 'className="bg-white border-border"')).toBe(0);
  });

  it('counts transition-all (DS-31) but not transition-colors or named properties', () => {
    expect(count('transition-all', 'transition-all hover:transition-all')).toBe(2);
    expect(count('transition-all', 'transition-colors transition-[transform,opacity] transition-allow')).toBe(0);
  });

  it('counts Framer transition delays and staggers (#191), including shorthand and nested keys', () => {
    expect(pattern('motion-delay').hardZero).toBe(true);
    expect(count('motion-delay', 'transition={{ delay: 0.6 }} transition={{ delay: 0.3 + index * 0.1, duration: 0.5 }}')).toBe(2);
    expect(count('motion-delay', 'const v = { show: { transition: { delayChildren: 0.2 } } };')).toBe(1);
    expect(count('motion-delay', "transition={{ 'delay': 1 }} transition={{ delay : motionDelay }}")).toBe(2);
    // Seeded bypasses: a variant stagger, a shorthand key, a multi-line variant transition,
    // a per-property transition, a spread transition and a transition object kept in a variable.
    expect(count('motion-delay', 'const container = { show: { opacity: 1, transition: { staggerChildren: 0.1 } } };')).toBe(1);
    expect(count('motion-delay', '<motion.div transition={{ duration: 0.2, delay }} />')).toBe(1);
    expect(count('motion-delay', ['show: {', '    transition: {', '        duration: 0.3,', '        staggerChildren: 0.05,', '    },', '},'].join('\n'))).toBe(1);
    expect(count('motion-delay', '<motion.div transition={{ opacity: { duration: 0.2, delay: 0.1 } }} />')).toBe(1);
    expect(count('motion-delay', '<motion.ul transition={{ ...spring, delayChildren: stagger(0.1) }} />')).toBe(1);
    expect(count('motion-delay', 'const fadeTransition: Transition = { duration: 0.2, delay: 0.4 };')).toBe(1);
  });

  it('does not count delay names outside Framer transition objects', () => {
    expect(count('motion-delay', 'function wait(delay: number) { return sleep(delay); }')).toBe(0);
    expect(count('motion-delay', 'interface Opts { delay: number; staggerChildren?: number }')).toBe(0);
    expect(count('motion-delay', 'const ms = fast ? delay : 0;')).toBe(0);
    expect(count('motion-delay', 'const debounced = useDebounce(value, { delay: 300 });')).toBe(0);
    expect(count('motion-delay', 'transition={{ duration: 0.2 }} retryDelay: 3 debounceDelayMs: 300 setTimeout(go, delay)')).toBe(0);
    expect(count('motion-delay', '<motion.div transition={{ duration: fast ? delay : 0 }} />')).toBe(0);
    // The transition object ends at its closing brace; a later options object is not inside it.
    expect(count('motion-delay', '<motion.div transition={{ duration: 0.2 }} />\n<Tooltip options={{ delay: 300 }} />')).toBe(0);
    expect(count('motion-delay', '<div className="transition-colors" data-x={{ delay: 1 }} />')).toBe(0);
  });

  it('counts sub-11px arbitrary font sizes and font-black only', () => {
    expect(count('micro-font', 'text-[9px] text-[10px] text-[10.5px] text-[11px] text-[12px]')).toBe(3);
    expect(count('font-black', 'font-black md:font-black font-bold')).toBe(2);
  });

  it('bans raw elements outside primitives but not inside them', () => {
    const source = '<button type="button" /> <input value={v} /> <textarea /> <table>';
    expect(count('raw-button', source)).toBe(1);
    expect(count('raw-text-input', source)).toBe(2);
    expect(count('raw-table', source)).toBe(1);
    expect(count('raw-button', source, 'src/components/ui/button.tsx')).toBe(0);
    expect(count('raw-text-input', source, 'src/components/ui/input.tsx')).toBe(0);
    expect(count('raw-table', source, 'src/components/tables/SortableTable.tsx')).toBe(0);
    expect(count('raw-table', source, 'src/components/tables/Pagination.tsx')).toBe(1);
  });

  it('counts animated and aliased bypasses of the element bans (roadmap 4.5)', () => {
    expect(count('raw-button', '<motion.button type="button" onClick={go}>')).toBe(1);
    expect(count('raw-button', "const MotionButton = motion.create('button'); const Old = motion(\"button\");")).toBe(2);
    expect(count('raw-button', '<div role="button" tabIndex={0}> <span role={\'button\'}>')).toBe(2);
    expect(count('raw-button', '<a onClick={() => go()} className="x"> <motion.a onClick={go}>')).toBe(2);
    expect(count('raw-button', '<a href="/x" onClick={track}> <Button onClick={go}>')).toBe(0);
    expect(count('raw-button', "const SELECTOR = 'a, button, [role=\"button\"]';")).toBe(0);
    expect(count('raw-text-input', '<motion.input value={v} /> <motion.textarea />')).toBe(2);
    expect(count('raw-text-input', "motion.create('input')")).toBe(1);
    expect(count('raw-table', "<motion.table> motion.create('table')")).toBe(2);
    expect(count('raw-button', '<motion.button />', 'src/components/ui/button.tsx')).toBe(0);
  });

  it('marks every pattern hard zero except the allowlisted ones, each with a reason', () => {
    const allowlisted = PATTERNS.filter((entry: Pattern) => !entry.hardZero).map((entry: Pattern) => entry.id).sort();
    expect(allowlisted).toEqual(['hex-literal', 'important-css']);
    for (const entry of PATTERNS.filter((candidate: Pattern) => !candidate.hardZero)) {
      for (const reason of Object.values(entry.allowlist ?? {})) {
        expect(String(reason).length).toBeGreaterThan(20);
      }
    }
  });

  it('counts hand-styled segmented options (#187) but not the shared SegmentedControl or plain toggles', () => {
    expect(pattern('segmented-adhoc').hardZero).toBe(true);
    // A pressed Button whose selected look is swapped in by a variant ternary.
    expect(count('segmented-adhoc', "<Button size=\"compact\" variant={!roleFilter ? 'accent' : 'secondary'} onClick={() => setRoleFilter('')} aria-pressed={!roleFilter}>")).toBe(1);
    // ... or by a conditional accent / foreground fill class (multi-line opening tag).
    expect(
      count(
        'segmented-adhoc',
        [
          '<Button',
          '    variant="secondary"',
          '    aria-pressed={view === option.value}',
          '    onClick={() => onViewChange(option.value)}',
          "    className={cn('px-4', view === option.value ? 'bg-accent text-accent-foreground shadow-lg shadow-accent/20' : '')}",
          '>',
        ].join('\n'),
      ),
    ).toBe(1);
    expect(count('segmented-adhoc', "<Button variant=\"ghost\" aria-pressed={active} className={cn('rounded-full', active ? 'bg-foreground text-background' : 'text-muted-foreground')}>")).toBe(1);
    // Not counted: the shared control, an attribute-driven toggle, a variant ternary without
    // aria-pressed, and the primitive implementations themselves.
    expect(count('segmented-adhoc', '<SegmentedControl aria-label="View" options={views} value={view} onValueChange={setView} />')).toBe(0);
    expect(count('segmented-adhoc', '<Button variant="outline" aria-pressed={compare} className="aria-pressed:bg-accent/15">')).toBe(0);
    expect(count('segmented-adhoc', "<Button variant={isDanger ? 'destructive' : 'accent'} onClick={confirm}>")).toBe(0);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} variant={on ? 'accent' : 'ghost'} />", 'src/components/ui/segmented-control.tsx')).toBe(0);
  });

  it('counts segmented-option bypasses: inverted ternaries, && / object classes and `>` inside attributes (#187)', () => {
    // Seeded bypasses of the first version of the pattern.
    expect(count('segmented-adhoc', "<Button aria-pressed={on} variant={!on ? 'ghost' : 'accent'} onClick={pick}>")).toBe(1);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} className={cn('px-3', on && 'bg-accent text-accent-foreground')}>")).toBe(1);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} className={cn('px-3', { 'bg-accent text-accent-foreground': on })}>")).toBe(1);
    expect(count('segmented-adhoc', "<Button aria-pressed={count > 0} variant={count > 0 ? 'accent' : 'ghost'} onClick={pick}>")).toBe(1);
    expect(
      count(
        'segmented-adhoc',
        [
          '<Button',
          '    onClick={() => setView(option.value)}',
          '    aria-pressed={view === option.value && items.length > 0}',
          "    className={cn('px-4', { 'bg-foreground text-background': view === option.value })}",
          '>',
        ].join('\n'),
      ),
    ).toBe(1);
  });

  it('does not count a selected tint or a conditional fill outside the pressed Button tag (#187)', () => {
    expect(count('segmented-adhoc', "<Button aria-pressed={on} className={cn('px-3', on ? 'bg-accent/10 text-accent-text' : '')}>")).toBe(0);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} className={cn(on && 'bg-accent-foreground/5')}>")).toBe(0);
    expect(count('segmented-adhoc', "<Button aria-pressed={n > 0} onClick={pick}>Go</Button> <div className={on ? 'bg-accent' : ''} />")).toBe(0);
    expect(count('segmented-adhoc', "<Button variant=\"ghost\" aria-pressed={isPressed} className={cn('border', isPressed ? level.color : 'bg-tint/5')}>")).toBe(0);
  });

  it('does not count non-text inputs as raw text inputs', () => {
    expect(count('raw-text-input', '<input type="checkbox" /> <input type="hidden" /> <input type="text" />')).toBe(1);
    expect(count('raw-text-input', "<input onChange={(e) => set(e.target.checked)} type={'checkbox'} />")).toBe(0);
    expect(count('raw-text-input', '<input onChange={(e) => set(e.target.value)} type="text" />')).toBe(1);
  });

  it('counts dark: variants but not object keys named dark', () => {
    expect(count('dark-variant', 'className="dark:bg-black dark:!text-white"')).toBe(2);
    expect(count('dark-variant', "const palette = { dark: '#000', light: '#fff' };")).toBe(0);
  });

  it('counts style props, btn classes and pill recipes', () => {
    expect(count('inline-style', '<div style={{ width: 4 }} /><div style={styles} />')).toBe(2);
    expect(count('btn-classes', 'className="btn-primary" className="btn-secondary btn-ghost"')).toBe(2);
    expect(count('pill-inline', '<span className="px-2 py-0.5 text-xs">\n<span className="px-2 py-0.5 text-sm">')).toBe(1);
    expect(count('pill-inline', '<span className="px-2 py-0.5 text-[10px] font-bold">')).toBe(1);
    expect(count('pill-inline', '<span className="px-2 py-0.5 text-xs-tight">')).toBe(0);
  });

  it('counts !important only in CSS and source patterns only in TS/TSX', () => {
    expect(countPattern(pattern('important-css'), 'src/index.css', 'a { color: red !important; }')).toBe(1);
    expect(countPattern(pattern('important-css'), 'src/pages/Probe.tsx', "'!important'")).toBe(0);
    expect(countPattern(pattern('text-white'), 'src/index.css', '.x { @apply text-white; }')).toBe(0);
  });

  it('excludes tests from the scan', () => {
    expect(isScannedPath('src/pages/Probe.tsx')).toBe(true);
    expect(isScannedPath('src/index.css')).toBe(true);
    expect(isScannedPath('src/pages/Probe.test.tsx')).toBe(false);
    expect(isScannedPath('src/pages/__tests__/Probe.tsx')).toBe(false);
    expect(isScannedPath('src/pages/data.json')).toBe(false);
  });
});

describe('ui-consistency-ratchet comparison', () => {
  const files = [
    { path: 'src/pages/A.tsx', source: '<p className="text-white bg-white/5" />' },
    { path: 'src/pages/B.tsx', source: '<p className="text-foreground" />' },
    { path: 'src/pages/A.test.tsx', source: '<p className="text-white" />' },
  ];

  it('builds per-pattern, per-file counts and omits zero counts', () => {
    const counts = buildCounts(files);
    expect(counts['text-white']).toEqual({ 'src/pages/A.tsx': 1 });
    expect(counts['white-alpha']).toEqual({ 'src/pages/A.tsx': 1 });
    expect(counts['raw-button']).toEqual({});
  });

  const HEX_FILE = 'src/hooks/useRiskHubConfig.ts';

  it('fails a hard-zero pattern on any match, whatever the baseline says', () => {
    const result = compareCounts({ 'text-white': { 'src/pages/A.tsx': 5 } }, { 'text-white': { 'src/pages/A.tsx': 1 } });

    expect(result.increases).toEqual([{ pattern: 'text-white', file: 'src/pages/A.tsx', before: 0, after: 1 }]);
    expect(result.unbaselined).toEqual([]);
    expect(result.retired).toEqual(['text-white']);
  });

  it('fails an allowlisted pattern on an increase in its file and on any unlisted file', () => {
    const baseline = { 'hex-literal': { [HEX_FILE]: 1, 'src/pages/Unlisted.tsx': 4 } };
    const current = { 'hex-literal': { [HEX_FILE]: 2, 'src/pages/Unlisted.tsx': 1, 'src/pages/New.tsx': 1 } };
    const result = compareCounts(baseline, current);

    expect(result.increases).toEqual([
      { pattern: 'hex-literal', file: HEX_FILE, before: 1, after: 2 },
      { pattern: 'hex-literal', file: 'src/pages/New.tsx', before: 0, after: 1 },
      { pattern: 'hex-literal', file: 'src/pages/Unlisted.tsx', before: 0, after: 1 },
    ]);
    expect(result.totals).toHaveProperty('hex-literal', { before: 1, after: 4 });
    expect(formatComparison(result).join('\n')).toContain('src/pages/New.tsx  0 -> 1 (+1)');
  });

  it('reports decreases (including deleted files) without failing', () => {
    const baseline = { 'hex-literal': { [HEX_FILE]: 3 } };
    const result = compareCounts(baseline, { 'hex-literal': { [HEX_FILE]: 1 } });

    expect(result.increases).toEqual([]);
    expect(result.decreases).toEqual([{ pattern: 'hex-literal', file: HEX_FILE, before: 3, after: 1 }]);
    expect(compareCounts(baseline, { 'hex-literal': {} }).decreases).toHaveLength(1);
  });

  it('flags allowlisted patterns without a baseline and drops retired or hard-zero baseline entries', () => {
    const result = compareCounts({ retired: { 'src/x.tsx': 1 }, 'text-white': {} }, { 'hex-literal': {}, 'text-white': {} });
    expect(result.unbaselined).toEqual(['hex-literal']);
    expect(result.retired).toEqual(['retired', 'text-white']);
  });

  it('only lets --update-baseline lower counts unless forced, and never records hard-zero patterns', () => {
    const baseline = { 'hex-literal': { [HEX_FILE]: 1 } };

    const lowered = planBaselineUpdate(baseline, { 'hex-literal': {}, 'text-white': {} });
    expect(lowered.ok).toBe(true);
    expect(lowered.document?.counts['hex-literal']).toEqual({});
    expect(lowered.document?.totals['hex-literal']).toBe(0);
    expect(lowered.document?.counts).not.toHaveProperty('text-white');

    const raised = planBaselineUpdate(baseline, { 'hex-literal': { [HEX_FILE]: 2 } });
    expect(raised.ok).toBe(false);
    expect(raised.document).toBeNull();

    const forced = planBaselineUpdate(baseline, { 'hex-literal': { [HEX_FILE]: 2 } }, { force: true });
    expect(forced.ok).toBe(true);
    expect(forced.document?.counts['hex-literal']).toEqual({ [HEX_FILE]: 2 });
  });
});
