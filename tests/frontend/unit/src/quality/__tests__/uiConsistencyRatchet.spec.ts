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

  // motion-delay only reads files that import Framer Motion (its `fileFilter`).
  const FRAMER_IMPORT = "import { motion } from 'framer-motion';\n";
  const framer = (body: string) => `${FRAMER_IMPORT}${body}`;

  it('counts Framer transition delays and staggers (#191), including shorthand and nested keys', () => {
    expect(pattern('motion-delay').hardZero).toBe(true);
    expect(count('motion-delay', framer('transition={{ delay: 0.6 }} transition={{ delay: 0.3 + index * 0.1, duration: 0.5 }}'))).toBe(2);
    expect(count('motion-delay', framer('const v = { show: { transition: { delayChildren: 0.2 } } };'))).toBe(1);
    expect(count('motion-delay', framer("transition={{ 'delay': 1 }} transition={{ delay : motionDelay }}"))).toBe(2);
    expect(count('motion-delay', framer('const container = { show: { opacity: 1, transition: { staggerChildren: 0.1 } } };'))).toBe(1);
    expect(count('motion-delay', framer('<motion.div transition={{ duration: 0.2, delay }} />'))).toBe(1);
    expect(count('motion-delay', framer(['show: {', '    transition: {', '        duration: 0.3,', '        staggerChildren: 0.05,', '    },', '},'].join('\n')))).toBe(1);
    expect(count('motion-delay', framer('<motion.div transition={{ opacity: { duration: 0.2, delay: 0.1 } }} />'))).toBe(1);
    expect(count('motion-delay', framer('<motion.ul transition={{ ...spring, delayChildren: stagger(0.1) }} />'))).toBe(1);
    expect(count('motion-delay', framer('const fadeTransition: Transition = { duration: 0.2, delay: 0.4 };'))).toBe(1);
  });

  it('counts timing keys wherever a Framer file builds an object, not only in transition props (R2-P2)', () => {
    // Seeded bypasses of the transition-scoped look-behind (each counted 0 by it).
    expect(count('motion-delay', framer('const t = { delay: 0.3 };\n<motion.div transition={t} />'))).toBe(1);
    expect(count('motion-delay', framer('const entrance = { opacity: 1, y: 0, delay: 0.6 };'))).toBe(1);
    expect(count('motion-delay', framer('const ENTRANCE_TRANSITION = { delay: 0.3 };'))).toBe(1);
    expect(count('motion-delay', framer('<motion.div transition={reduce ? { duration: 0 } : { delay: 0.3 }} />'))).toBe(1);
    expect(count('motion-delay', framer('transition={{ duration: 0.2, /* staged */ delay: 0.3 }}'))).toBe(1);
    expect(count('motion-delay', framer('transition={{ duration: 0.2, // staged\n  delay: 0.3 }}'))).toBe(1);
    expect(count('motion-delay', framer('transition={{ x: { y: { opacity: { delay: 0.1 } } } }}'))).toBe(1);
    expect(count('motion-delay', framer('const t = useMemo(() => ({ delay: 0.3 }), []);'))).toBe(1);
    expect(count('motion-delay', framer('animate(el, { opacity: 1 }, { delay });'))).toBe(1);
    expect(count('motion-delay', framer('animate(el, { opacity: 1 }, { "staggerChildren": 0.1 });'))).toBe(1);
    // `motion/react` (the renamed package) and type-only imports enable the filter too.
    expect(count('motion-delay', "import { motion } from 'motion/react';\nconst t = { delay: 0.3 };")).toBe(1);
    expect(count('motion-delay', "import * as m from 'motion/react-client';\nconst t = { delay: 0.3 };")).toBe(1);
    expect(count('motion-delay', "import type { Transition } from 'framer-motion';\nconst t: Transition = { delay: 0.3 };")).toBe(1);
  });

  it('does not count delay names that are not object keys, nor any key outside Framer files', () => {
    // In a Framer file: parameters, ternaries, member reads, call arguments and other names.
    expect(count('motion-delay', framer('function wait(delay: number) { return sleep(delay); }'))).toBe(0);
    expect(count('motion-delay', framer('const ms = fast ? delay : 0;'))).toBe(0);
    expect(count('motion-delay', framer('transition={{ duration: 0.2 }} retryDelay: 3 debounceDelayMs: 300 setTimeout(go, delay)'))).toBe(0);
    expect(count('motion-delay', framer('<motion.div transition={{ duration: fast ? delay : 0 }} />'))).toBe(0);
    expect(count('motion-delay', framer('const x = { ms: options.delay, list: [delay, 1] };'))).toBe(0);
    // Cheap type-position exclusions: optional fields and primitive-typed fields.
    expect(count('motion-delay', framer('interface Opts { delay: number; staggerChildren?: number }'))).toBe(0);
    expect(count('motion-delay', framer('type Props = { delayChildren: number, label: string }'))).toBe(0);
    // Outside Framer files a delay option is ordinary code (debounce, retry, tooltips).
    expect(count('motion-delay', 'const debounced = useDebounce(value, { delay: 300 });')).toBe(0);
    expect(count('motion-delay', 'function wait(delay: number) { return sleep(delay); }')).toBe(0);
    expect(count('motion-delay', '<Tooltip options={{ delay: 300 }} />')).toBe(0);
    // A comment that merely mentions the package does not enable the filter.
    expect(count('motion-delay', "// unlike framer-motion\nconst retry = { delay: 300 };")).toBe(0);
  });

  // #191 (C2-S2) motion-duration: Framer timing comes from `lib/motion.ts` named transitions.
  it('counts numeric Framer duration literals in Framer files at hard zero (#191, C2-S2)', () => {
    expect(pattern('motion-duration').hardZero).toBe(true);
    expect(count('motion-duration', framer('<motion.div transition={{ duration: 0.5 }} />'))).toBe(1);
    expect(count('motion-duration', framer('<motion.div transition={{ duration: 0 }} />'))).toBe(1);
    expect(count('motion-duration', framer("transition={{ opacity: { duration: 0.2 }, 'duration': 1 }}"))).toBe(2);
    expect(count('motion-duration', framer("const t = { ease: 'easeOut', duration: .3 };"))).toBe(1);
    expect(count('motion-duration', framer('animate(el, { x: 1 }, { duration: 300 / 1000 });'))).toBe(1);
    expect(count('motion-duration', framer('const t = {\n  // slow on purpose\n  duration: 0.5,\n};'))).toBe(1);
    expect(count('motion-duration', framer('<motion.div transition={reduce ? { duration: 0 } : named} />'))).toBe(1);
    expect(count('motion-duration', "import { motion } from 'motion/react';\nconst t = { duration: 0.4 };")).toBe(1);
    expect(count('motion-duration', "import type { Transition } from 'framer-motion';\nconst t: Transition = { duration: 1 };")).toBe(1);
  });

  it('leaves named transitions, non-literal durations, look-alike keys and non-Framer files uncounted (#191, C2-S2)', () => {
    expect(count('motion-duration', framer('<motion.div transition={{ duration: seconds(MOTION_DURATION_MS.base) }} />'))).toBe(0);
    expect(count('motion-duration', framer('<motion.div transition={pointerTransition} /> <motion.div transition={INSTANT_TRANSITION} />'))).toBe(0);
    expect(count('motion-duration', framer('const t = { duration };\ninterface Opts { duration: number }'))).toBe(0);
    expect(count('motion-duration', framer('const x = { durationMs: 300, animationDuration: 2 }; className="duration-500"'))).toBe(0);
    // Outside Framer files a duration is ordinary code (toasts, timers).
    expect(count('motion-duration', 'toast({ title, duration: 4000 });')).toBe(0);
    // The vocabulary itself is the one sanctioned place for the numbers.
    expect(count('motion-duration', framer('const INSTANT = { duration: 0 };'), 'src/lib/motion.ts')).toBe(0);
  });

  it('counts CSS and Tailwind delays at hard zero (R2-P2)', () => {
    expect(pattern('style-delay').hardZero).toBe(true);
    expect(pattern('css-delay').hardZero).toBe(true);
    expect(count('style-delay', 'className="transition-opacity delay-300 hover:delay-150 group-hover:delay-[250ms]"')).toBe(3);
    expect(count('style-delay', 'className="[transition-delay:200ms] [animation-delay:1s]"')).toBe(2);
    expect(count('style-delay', 'style={{ transitionDelay: "200ms", animationDelay: `${i * 50}ms` }}')).toBe(2);
    expect(count('style-delay', "const s = { 'transitionDelay': '1s' }; el.style.animationDelay = '2s';")).toBe(2);
    expect(count('style-delay', 'className="duration-300 ease-out" data-retry-delay-3 retry-delay-2 delayMs={300}')).toBe(0);
    expect(countPattern(pattern('css-delay'), 'src/index.css', '.a { transition-delay: 0.2s; animation-delay : 1s; }')).toBe(2);
    expect(countPattern(pattern('css-delay'), 'src/index.css', '.a { @apply opacity-0 delay-300; }')).toBe(1);
    expect(countPattern(pattern('css-delay'), 'src/index.css', '.a { transition-duration: 0.2s; --retry-delay: 1; }')).toBe(0);
    expect(countPattern(pattern('css-delay'), 'src/pages/Probe.tsx', 'transition-delay: 1s')).toBe(0);
  });

  it('counts sub-11px arbitrary font sizes and font-black only', () => {
    expect(count('micro-font', 'text-[9px] text-[10px] text-[10.5px] text-[11px] text-[12px]')).toBe(3);
    expect(count('font-black', 'font-black md:font-black font-bold')).toBe(2);
  });

  it('counts numeric inline font sizes below the 11px floor (#190, D6) but not 11px+ or named sizes', () => {
    expect(pattern('micro-font-inline').hardZero).toBe(true);
    // Seeded bypasses: Recharts tick objects, SVG/JSX props and CSS-in-JS strings.
    expect(count('micro-font-inline', 'tick={{ fill: chartTheme.axisTickFill, fontSize: 10, fontWeight: 700 }}')).toBe(1);
    expect(count('micro-font-inline', '<text fontSize={9} /> <Label fontSize="8" />')).toBe(2);
    expect(count('micro-font-inline', "labelStyle={{ fontSize: '10px' }} const s = { \"fontSize\": \"10.5px\" };")).toBe(2);
    expect(count('micro-font-inline', 'label={{ value, fontSize : 7.5 }}')).toBe(1);
    // Not counted: the floor and above, rem/em sizes, larger numbers that start with 1, and named constants.
    expect(count('micro-font-inline', 'tick={{ fontSize: 11 }} tick={{ fontSize: 12, fontWeight: 500 }}')).toBe(0);
    expect(count('micro-font-inline', "labelStyle={{ fontSize: '12px' }} <text fontSize={100} /> <text fontSize={14.5} />")).toBe(0);
    expect(count('micro-font-inline', "style.fontSize = '0.75rem'; tick={{ fontSize: CHART_ANNOTATION_FONT_SIZE }} fontSize: '1em'")).toBe(0);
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

  it('pins the ratchet pattern ids so adding, renaming or dropping one is a reviewed change', () => {
    expect(PATTERNS.map((entry: Pattern) => entry.id)).toEqual([
      'text-white', 'raw-palette', 'white-alpha', 'micro-font', 'micro-font-inline', 'font-black',
      'arbitrary-color', 'hex-literal', 'text-accent-as-text', 'dark-variant', 'inline-style', 'raw-button',
      'raw-text-input', 'raw-table', 'btn-classes', 'z-arbitrary', 'transition-all', 'motion-delay',
      'motion-duration',
      'style-delay', 'css-delay', 'radius-offscale', 'pill-inline', 'spinner-adhoc', 'segmented-adhoc',
      'time-eyebrow', 'heading-eyebrow', 'dialog-width-override', 'raw-glass-card',
      'card-padding-override', 'card-header-spacing',
      'important-css',
    ]);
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

  it('counts any selected-look variant swap and bg-primary fills on a pressed Button (R2-P4)', () => {
    // Seeded bypasses of the accent-only variant ternary.
    expect(count('segmented-adhoc', "<Button aria-pressed={sel} variant={sel ? 'secondary' : 'ghost'} onClick={pick}>")).toBe(1);
    expect(count('segmented-adhoc', "<Button aria-pressed={sel} variant={sel ? 'default' : 'outline'} onClick={pick}>")).toBe(1);
    expect(count('segmented-adhoc', '<Button aria-pressed={sel} variant={sel ? SELECTED_VARIANT : IDLE_VARIANT} onClick={pick}>')).toBe(1);
    expect(count('segmented-adhoc', '<Button aria-pressed={sel} variant={variantFor(sel)} onClick={pick}>')).toBe(1);
    expect(count('segmented-adhoc', '<Button aria-pressed={sel} variant={styles.variantFor(sel)} onClick={pick}>')).toBe(1);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} className={cn('px-3', on ? 'bg-primary text-primary-foreground' : '')}>")).toBe(1);
    // aria-pressed passed through an object spread.
    expect(count('segmented-adhoc', "<Button {...{ 'aria-pressed': sel }} variant={sel ? 'accent' : 'ghost'} onClick={pick}>")).toBe(1);
    expect(count('segmented-adhoc', "<Button {...{ \"aria-pressed\": sel }} className={cn(sel && 'bg-accent')}>")).toBe(1);
  });

  it('counts pressed Buttons that swap any tone or opaque class in by state (#187 FilterBar / ResolveOrphan shapes)', () => {
    // A tone variant ternary (not only the selected-look set) on a pressed toggle: the shape #187
    // left uncounted until ResolveOrphanOwnerSelection moved to SegmentedControl.
    expect(count('segmented-adhoc', "<Button type=\"button\" size=\"compact\" variant={isDepartmentFilterActive ? 'success' : 'outline'} aria-pressed={isDepartmentFilterActive}>")).toBe(1);
    expect(count('segmented-adhoc', "<Button aria-pressed={active} variant={active ? 'success' : 'outline'} onClick={toggle}>")).toBe(1);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} variant={on ? tone : 'ghost'} onClick={toggle}>")).toBe(1);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} variant={on?'success':'outline'} onClick={toggle}>")).toBe(1);
    // A pressed chip painting its own selected fill through an opaque className branch.
    expect(count('segmented-adhoc', "<Button variant=\"ghost\" aria-pressed={isPressed} className={cn('border', isPressed ? level.color : 'bg-tint/5')}>")).toBe(1);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} className={cn('border', on ? 'bg-tint/5' : idleClass)}>")).toBe(1);
    expect(
      count(
        'segmented-adhoc',
        [
          '<Button',
          '    key={level.value}',
          '    variant="ghost"',
          '    size="compact"',
          '    aria-pressed={isPressed}',
          '    onClick={() => setRiskLevel(level.value)}',
          "    className={cn('border font-bold', isPressed ? level.color : 'border-transparent bg-tint/5 text-muted-foreground')}",
          '>',
        ].join('\n'),
      ),
    ).toBe(1);
  });

  it('leaves unrelated variant and className shapes uncounted (R2-P4, #187)', () => {
    // A fixed variant, a variant chosen without aria-pressed, a pressed Button tinted by attribute.
    expect(count('segmented-adhoc', '<Button aria-pressed={on} variant="outline" className="aria-pressed:bg-primary/15">')).toBe(0);
    expect(count('segmented-adhoc', '<Button variant={variantFor(on)} onClick={pick}>')).toBe(0);
    expect(count('segmented-adhoc', "<Button variant={isPrimary ? 'accent' : 'outline'} onClick={go}>")).toBe(0);
    expect(count('segmented-adhoc', "<Button {...{ 'data-x': on }} variant={on ? 'accent' : 'ghost'}>")).toBe(0);
    // Optional chaining / nullish coalescing is not a ternary; a ternary outside className is not a look.
    expect(count('segmented-adhoc', "<Button aria-pressed={on} variant={opts?.variant ?? 'ghost'} onClick={pick}>")).toBe(0);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} className={cn('aria-pressed:bg-accent/15', user?.name && 'pl-2', size ?? 'h-8')}>")).toBe(0);
    expect(count('segmented-adhoc', '<Button aria-pressed={on} onClick={() => setOn(on ? next : prev)} className="aria-pressed:bg-accent/15">')).toBe(0);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} className={cn('px-3', on ? 'ring-1' : undefined)}>")).toBe(0);
  });

  it('does not count a selected tint or a conditional fill outside the pressed Button tag (#187)', () => {
    expect(count('segmented-adhoc', "<Button aria-pressed={on} className={cn('px-3', on ? 'bg-accent/10 text-accent-text' : '')}>")).toBe(0);
    expect(count('segmented-adhoc', "<Button aria-pressed={on} className={cn(on && 'bg-accent-foreground/5')}>")).toBe(0);
    expect(count('segmented-adhoc', "<Button aria-pressed={n > 0} onClick={pick}>Go</Button> <div className={on ? 'bg-accent' : ''} />")).toBe(0);
    expect(count('segmented-adhoc', "<Button aria-pressed={n > 0} onClick={pick}>Go</Button> <div className={on ? level.color : ''} />")).toBe(0);
  });

  it('counts a timestamp drawn as an eyebrow at hard zero (R2-S2)', () => {
    expect(pattern('time-eyebrow').hardZero).toBe(true);
    expect(count('time-eyebrow', '<time className="text-eyebrow">{t}</time>')).toBe(1);
    expect(count('time-eyebrow', "<time dateTime={at} className={cn('shrink-0', 'text-eyebrow')}>{t}</time>")).toBe(1);
    expect(count('time-eyebrow', "<time\n  dateTime={items.length > 0 ? at : undefined}\n  className={cn(compact && 'text-eyebrow')}\n>")).toBe(1);
    expect(count('time-eyebrow', '<motion.time className="mt-1 text-eyebrow" />')).toBe(1);
    expect(count('time-eyebrow', '<time className="text-xs font-medium text-muted-foreground">{t}</time>')).toBe(0);
    // The eyebrow on a sibling after the time element closes is not the time's recipe.
    expect(count('time-eyebrow', '<time dateTime={at}>{t}</time> <p className="text-eyebrow">Due</p>')).toBe(0);
    expect(count('time-eyebrow', '<time dateTime={n > 0 ? a : b}>{t}</time><dt className="text-eyebrow" />')).toBe(0);
    expect(count('time-eyebrow', '<timeline className="text-eyebrow" />')).toBe(0);
  });

  it('counts a heading drawn as an eyebrow (#185), including motion, CardTitle and multi-line tags', () => {
    expect(pattern('heading-eyebrow').hardZero).toBe(true);
    expect(pattern('heading-eyebrow').allowlist).toBeUndefined();
    expect(count('heading-eyebrow', '<h3 className="text-eyebrow">Archived risks</h3>')).toBe(1);
    expect(count('heading-eyebrow', '<h2 className="text-eyebrow mb-4 flex items-center gap-2">Link risk</h2>')).toBe(1);
    // Bypasses: a computed class, a template literal, a motion heading, the CardTitle primitive and a
    // multi-line tag whose attributes contain `>` before the class.
    expect(count('heading-eyebrow', "<h4 id={id} className={cn('mb-3', 'text-eyebrow')}>Notes</h4>")).toBe(1);
    expect(count('heading-eyebrow', '<h2 className={`text-eyebrow ${scoreColor(score)}`}>Gross score</h2>')).toBe(1);
    expect(count('heading-eyebrow', '<motion.h3 layout className="text-eyebrow">Drafts</motion.h3>')).toBe(1);
    expect(count('heading-eyebrow', '<CardTitle as="h3" className="text-eyebrow">Inputs</CardTitle>')).toBe(1);
    expect(count('heading-eyebrow', '<h5\n  id={`${testId ?? \'x\'}-context`}\n  hidden={rows.length > 0}\n  className="mb-3 text-eyebrow"\n>')).toBe(1);
    // Not counted: the eyebrow roles (caption, dt, CardHeader eyebrow), an eyebrow on a sibling after
    // the heading closes, the card-title recipe and other heading-like tags.
    expect(count('heading-eyebrow', '<p className="text-eyebrow">Kicker</p><dt className="text-eyebrow">Owner</dt>')).toBe(0);
    expect(count('heading-eyebrow', '<CardHeader eyebrow="Overview" title="Recent activity" />')).toBe(0);
    expect(count('heading-eyebrow', '<h3 className="font-heading text-base font-semibold">Drafts</h3><span className="text-eyebrow">3</span>')).toBe(0);
    expect(count('heading-eyebrow', '<CardTitle as="h3">Inputs</CardTitle>')).toBe(0);
    expect(count('heading-eyebrow', '<header className="text-eyebrow" /><h3x className="text-eyebrow" />')).toBe(0);
  });

  it('counts uppercase heading look-alikes and role="heading" eyebrows at hard zero (#185 C3-g2)', () => {
    // Seeded bypasses: the hand-rolled caption recipe on a heading, a variant, and role="heading".
    expect(count('heading-eyebrow', '<h4 className="text-xs font-semibold uppercase tracking-wider">Last dispatch</h4>')).toBe(1);
    expect(count('heading-eyebrow', '<h3 className="text-sm font-bold uppercase">Compare records</h3>')).toBe(1);
    expect(count('heading-eyebrow', "<h2 className={cn('md:uppercase', isOpen && 'mb-2')}>Filters</h2>")).toBe(1);
    expect(count('heading-eyebrow', '<div role="heading" aria-level={3} className="text-eyebrow">Notes</div>')).toBe(1);
    expect(count('heading-eyebrow', "<span role={'heading'} aria-level={4} className=\"uppercase\">Notes</span>")).toBe(1);
    // One tag counts once, even when it is a heading with role="heading", eyebrow and uppercase.
    expect(count('heading-eyebrow', '<h3 role="heading" className="text-eyebrow uppercase">x</h3>')).toBe(1);
    // Not counted: uppercase captions that are not headings, look-alike tokens and other roles.
    expect(count('heading-eyebrow', '<p className="text-xs uppercase tracking-wider">Kicker</p>')).toBe(0);
    expect(count('heading-eyebrow', '<h3 className="normal-case not-uppercase">x</h3>')).toBe(0);
    expect(count('heading-eyebrow', '<div role="status" className="text-eyebrow">Saved</div>')).toBe(0);
    expect(count('heading-eyebrow', '<h3 className="font-heading">x</h3><p className="uppercase">y</p>')).toBe(0);
  });

  it('counts padding overrides on a Card or after cardClassName() at hard zero (#188 C1-S5)', () => {
    expect(pattern('card-padding-override').hardZero).toBe(true);
    // Seeded bypasses: a utility on Card / MotionCard (incl. variants, arbitrary values, multi-line
    // tags) and a padding string after cardClassName() in the same expression.
    expect(count('card-padding-override', '<Card className="text-center py-12">x</Card>')).toBe(1);
    expect(count('card-padding-override', '<Card tone="nested" padding="compact" className="p-5">x</Card>')).toBe(1);
    expect(count('card-padding-override', "<MotionCard initial={false} className={cn('flex', 'lg:px-[18px]')}>x</MotionCard>")).toBe(1);
    expect(count('card-padding-override', '<Card\n  as="section"\n  className={`gap-4 ${tone} pt-2`}\n>')).toBe(1);
    expect(count('card-padding-override', "<EmptyState className={cn(cardClassName(), 'py-16')} />")).toBe(1);
    expect(count('card-padding-override', "<div className={cn(on ? cardClassName({ tone: 'nested' }) : undefined, 'text-center py-12')} />")).toBe(1);
    // Not counted: the named padding steps, non-padding utilities, a padding class on a child, and
    // a later, unrelated class string.
    expect(count('card-padding-override', '<Card padding="none" className="overflow-hidden space-y-4">x</Card>')).toBe(0);
    expect(count('card-padding-override', '<Card padding="compact"><div className="p-4">x</div></Card>')).toBe(0);
    expect(count('card-padding-override', "<Link className={cn(cardClassName({ interactive: true }), 'block focus-ring')} />")).toBe(0);
    expect(count('card-padding-override', '<div className={cardClassName()}><p className="py-2">x</p></div>')).toBe(0);
    expect(count('card-padding-override', '<CardHeader className="p-6" />')).toBe(0);
    expect(count('card-padding-override', '<Card className="p-5" />', 'src/components/ui/state.tsx')).toBe(0);
  });

  it('counts margin, padding or a rule on CardHeader at hard zero (#185 card header spacing)', () => {
    expect(pattern('card-header-spacing').hardZero).toBe(true);
    // Seeded bypasses: margins (incl. negative and variants), a padding + rule recipe, multi-line tags.
    expect(count('card-header-spacing', '<CardHeader title={t(\'x\')} icon={Shield} className="mb-8" />')).toBe(1);
    expect(count('card-header-spacing', '<CardHeader\n  title={title}\n  className="mb-0 border-b border-border p-6"\n/>')).toBe(1);
    expect(count('card-header-spacing', "<CardHeader className={cn('lg:-mt-2', compact && 'gap-2')} title=\"x\" />")).toBe(1);
    expect(count('card-header-spacing', '<CardHeader className="border-b" title="x" />')).toBe(1);
    // Not counted: the API (divider / inset), non-spacing classes, a following element's margin.
    expect(count('card-header-spacing', '<CardHeader title="x" divider />')).toBe(0);
    expect(count('card-header-spacing', '<CardHeader title="x" inset className="items-center" />')).toBe(0);
    expect(count('card-header-spacing', '<CardHeader title="x" /><div className="mb-6" />')).toBe(0);
    expect(count('card-header-spacing', '<CardHeaderRow className="mb-6" /><Card className="border-border" />')).toBe(0);
  });

  it('counts any className on DialogShell as a width override (#189) but not purpose sizes', () => {
    expect(pattern('dialog-width-override').hardZero).toBe(true);
    expect(count('dialog-width-override', '<DialogShell isOpen={open} onClose={close} titleId={id} size="md" className="max-w-lg">')).toBe(1);
    expect(
      count(
        'dialog-width-override',
        ['<DialogShell', '    isOpen={isOpen}', '    onClose={() => setOpen(false)}', '    size="xl"', "    className={cn('max-w-3xl')}", '>'].join('\n'),
      ),
    ).toBe(1);
    expect(count('dialog-width-override', '<DialogShell isOpen onClose={onClose} titleId={titleId} size="wide" className="min-h-[20rem]">')).toBe(1);
    // A `>` inside an attribute does not end the opening tag.
    expect(count('dialog-width-override', '<DialogShell isOpen={rows.length > 0} onClose={close} className="max-w-5xl">')).toBe(1);
    // Not counted: a purpose size alone, className on the dialog's own sections, and the primitive.
    expect(count('dialog-width-override', '<DialogShell isOpen={open} onClose={() => close()} titleId={id} size="standard">')).toBe(0);
    expect(count('dialog-width-override', '<DialogShell isOpen size="wide"><DialogBody className="space-y-4" /></DialogShell>')).toBe(0);
    expect(count('dialog-width-override', '<DialogShell isOpen={n > 0} size="wide"><DialogBody className="space-y-4" /></DialogShell>')).toBe(0);
    expect(count('dialog-width-override', '<DialogShell className="max-w-lg">', 'src/components/ui/dialog.tsx')).toBe(0);
  });

  it('counts a hand-written glass-card class token at hard zero (#188) in every string position', () => {
    expect(pattern('raw-glass-card').hardZero).toBe(true);
    // Seeded bypasses: a className string, a cn() argument, a ternary branch, a constant, a
    // template literal (inline and on its own line) and a motion element's className.
    expect(count('raw-glass-card', '<div className="glass-card p-4">')).toBe(1);
    expect(count('raw-glass-card', "<section className={cn('glass-card', isOpen && 'ring-2')}>")).toBe(1);
    expect(count('raw-glass-card', "const surface = variant === 'card' ? 'glass-card !p-0' : undefined;")).toBe(1);
    expect(count('raw-glass-card', "const CARD = 'flex glass-card';")).toBe(1);
    expect(count('raw-glass-card', '<div className={`glass-card ${tone}`} />')).toBe(1);
    expect(count('raw-glass-card', ['<div className={`', '    glass-card', '    ${tone}', '`} />'].join('\n'))).toBe(1);
    expect(count('raw-glass-card', '<motion.div initial={false} className="relative glass-card">')).toBe(1);
    expect(count('raw-glass-card', "<Link to={href} className={cn('block', 'glass-card')}>")).toBe(1);
  });

  it('leaves the Card API, look-alike classes, comments and the primitive uncounted (#188)', () => {
    expect(count('raw-glass-card', '<Card padding="compact" className="flex gap-4">')).toBe(0);
    expect(count('raw-glass-card', "<Link className={cn(cardClassName({ interactive: true }), 'block')} />")).toBe(0);
    expect(count('raw-glass-card', '<div className="my-glass-card glass-cards glass" />')).toBe(0);
    expect(count('raw-glass-card', '// The retired glass-card class is gone.')).toBe(0);
    expect(count('raw-glass-card', ['/**', ' * Replaces the old glass-card recipe.', ' */'].join('\n'))).toBe(0);
    expect(count('raw-glass-card', '{/* was glass-card */}')).toBe(0);
    expect(count('raw-glass-card', '<div className="glass-card" />', 'src/components/ui/card.tsx')).toBe(0);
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

describe('ui-consistency-ratchet fileFilter', () => {
  const probe = { id: 'probe', kind: 'source', regex: /\bTODO\b/g, fileFilter: /^\/\/ @probe$/m, covers: 'engine test', hardZero: true };

  it('counts a pattern only in files whose whole content matches its fileFilter', () => {
    expect(countPattern(probe, 'src/pages/Probe.tsx', '// @probe\nTODO TODO')).toBe(2);
    expect(countPattern(probe, 'src/pages/Probe.tsx', 'TODO TODO')).toBe(0);
    expect(countPattern(probe, 'src/pages/Probe.tsx', 'TODO // @probe inline')).toBe(0);
  });

  it('combines a fileFilter with the pattern kind and feeds buildCounts', () => {
    expect(countPattern(probe, 'src/index.css', '// @probe\nTODO')).toBe(0);
    const counts = buildCounts(
      [
        { path: 'src/a.tsx', source: '// @probe\nTODO' },
        { path: 'src/b.tsx', source: 'TODO' },
      ],
      [probe],
    );
    expect(counts).toEqual({ probe: { 'src/a.tsx': 1 } });
  });

  it('is stateless across files even when the filter regex is global', () => {
    const globalFilter = { ...probe, fileFilter: /@probe/g };
    expect(countPattern(globalFilter, 'src/a.tsx', '@probe TODO')).toBe(1);
    expect(countPattern(globalFilter, 'src/b.tsx', '@probe TODO')).toBe(1);
  });

  it('rejects counters that could silently count only the first occurrence', () => {
    const partial = { ...probe, regex: /TODO/ };
    expect(() => {
      countPattern(partial, 'src/a.tsx', '// @probe\nTODO TODO');
    }).toThrow(/global pattern/);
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
