# frontend/src/components/ui

## Purpose

The shared primitive layer of the UI contract (audit 2026-09-30 §4): every
button, control, badge, card, message, dialog, tab set, table, page state and
toast in feature code comes from here. This README is the inventory (one entry
per file under **Contents**) plus the rules for using and extending it.

## Usage rules

- **Use the primitive, don't restyle it.** Feature code picks a named
  `variant` / `size` / `tone` instead of overriding height, radius or colour
  with local classes. Colour meaning comes from `lib/tones.ts` and
  `lib/severity.ts` (D1); no raw palette classes, hex literals, white-alpha
  classes or `dark:` variants (D3, D14) — the ratchet in
  `frontend/scripts/quality/ui-consistency-ratchet.mjs` holds them at a hard zero
  (only stored risk-type colour data is allowlisted).
- **One channel per message** (§4.15–4.16, D9):

  | Situation | Use |
  | --- | --- |
  | Outcome of a user action (save, archive, restore, send, copy) | `useFeedback().success` toast |
  | A row-level action failed in a list | `useFeedback().error({ messageKey })`; never the list's error state |
  | Blocking error scoped to a region | `InlineMessage tone="danger"` (`role="alert"`) in that region |
  | Persistent page state (pending approval, stale data, archived) | `InlineMessage` |
  | Field validation | `Field error` + one form-top `InlineMessage` |
  | Error inside an open dialog | the dialog's `errorText` |
  | Query-backed region | exactly one of the `state.tsx` states, or its data |
  | Approval queued after submit (D12) | back to the entity page + pending `InlineMessage` linking to `/approvals` + success toast |

- **Text and numbers:** every visible string goes through `t()`; render
  `errorKeys.*` / namespaced keys with `translateUiMessage(t, key)`; format
  dates, numbers, percentages, currency and counts with `useFormat()` from
  `@/i18n/hooks` — never `toLocaleString(` or `new Intl.*(` outside
  `src/i18n/` (see `docs/LOCALIZATION.md`, "Formatting and plurals").
- **Adding a primitive:** tokens only, `cn` class merging, forwarded ref and a
  `displayName` equal to the export name, translated defaults from `common`,
  an accessible name enforced at the type level where the control is
  icon-only, a contract test in `tests/frontend/unit/src/components/ui/`, at
  least one production consumer in the same change (the `cleanup:deadcode`
  gate), and an entry in **Contents** below.

## Contents

- `button.tsx` — shared action primitive; 40px default/icon and the only named
  compact exception (32px compact/iconCompact), plus 44px `lg`; safe native
  `type="button"`, and disabled + `aria-busy` loading behavior. Variants:
  `accent` is THE primary CTA and the default variant (D4; the deprecated
  `default` alias was removed in Phase 4); `secondary` (bordered, tint hover),
  `outline`, `ghost`, `destructive`, `warning`, `success`, `link`
  (`accent-text`).
  Icon-only sizes require `aria-label` or `aria-labelledby` at the type level.
- `BackButton.tsx` — labelled back navigation; `label` names the destination
  (D14). `to` renders a router link, `onClick` renders a button.
- `RefreshButton.tsx` — refresh affordance (`size`, `iconOnly`); spinning icon + `aria-busy` while
  `isFetching`, translated default name (`common:actions.refresh`).
- `input.tsx` — `Input` text/number/date input on the `inputVariants` cva
  recipe (§4.8): `size` `default` (40px) or `compact` (32px, filter bars and
  `SearchableEntitySelect`), optional decorative `leadingIcon`; invalid styling
  follows `aria-invalid`. `Textarea` and `NativeSelect` share the recipe.
- `textarea.tsx` — `Textarea` (≥5rem, `resize-y`; `autoResize` grows with the
  content). Feature forms use it instead of declaring a local textarea class
  (`TEXTAREA_CLASS` is gone).
- `checkbox.tsx` — `Checkbox`, a native checkbox with `onCheckedChange` and
  `indeterminate`; name it with `Field layout="inline"` or `aria-label`
  ("Select {name}" for row selection).
- `radio-group.tsx` — `RadioGroup` (`value`, `onValueChange`, `options` with
  optional `description`, `variant` `list`/`card`): native radios in a
  `fieldset role="radiogroup"` named by `legend` or a `Field group`; its ref
  points at the `fieldset`.
- `switch.tsx` — `Switch`, a `button role="switch" aria-checked` (44×24px,
  `bg-input` → `bg-accent`); `aria-label` or `aria-labelledby` is required at
  the type level. Space/Enter toggle.
- `multi-select.tsx` — `MultiSelect` (`options`, `value: string[]`,
  `onChange`): select-only combobox trigger with a selected-count summary
  (`formatSummary`) opening a Radix popover checkbox list (arrow keys, Space,
  Escape; optional `searchable`; `size` `default`/`compact`); removable `Badge`
  chips named "Remove {name}". Its ref points at the trigger.
  The popover is a `themed-select-content` layer, so it works inside
  `DialogShell`: Escape closes only the popover, and tabbing past either end of
  the list returns focus to the trigger instead of leaving the dialog.
- `native-select.tsx` — `NativeSelect`, a styled native `<select>` with the
  `Input` geometry for pre-auth, admin and simple filter forms. `overlay`
  renders only the transparent native `<select>` stretched over its positioned
  parent, which draws the visible control (the register Add-filter chip).
- `field.tsx` — `Field` owns the control id and hands `id` + `aria-labelledby`
  / `aria-describedby` / `aria-invalid` / `aria-required` to its child through
  a render-prop (spread it onto any control above). Props: `help`
  (description), `error`, `required` (aria-hidden `*`, D14), `optional`
  (translated "(optional)"), `labelVisuallyHidden`, `layout` `stack`/`inline`
  (Checkbox/Switch rows), `group` (text label for `RadioGroup`).
- `label.tsx` — `Label` on `@radix-ui/react-label` with the required `*`.
- `select.tsx` — Radix select primitives with the same 40px default geometry.
- `WizardFooter.tsx` — the multi-step form footer (§4.8, DS-10): Cancel (first
  step) or Back on the left as `secondary`, Next or the `type="submit"`
  primary on the right as `accent`; while `isSubmitting` the actions stay
  focusable but inert (`aria-disabled`) and the submit is `aria-busy`. Used by
  the Risk, Control and KRI wizards.
- `StepIndicator.tsx` — step list for the multi-step Risk, Control and KRI forms;
  marks the current step, and steps for which `isStepClickable` is true can be
  revisited through `onStepClick`.
- `ThemedSelect.tsx` — closed-list convenience API built on `select.tsx`. Name
  it with `Field` (`aria-labelledby`) or `triggerAriaLabel`; the unnamed
  overload is `@deprecated` (AX-04) and goes once Phase 3 migrates its callers.
- `badge.tsx` — `Badge` visual shell for status pills (§4.9): `tone` (from
  `lib/tones.ts`), `variant` soft/solid/outline, `size` `md` (12px, tables and
  headers) or `sm` (11px uppercase, dense cells only, D6), `shape` pill/rounded,
  decorative `icon`/`dot`, `srLabel` for icon-only or abbreviated badges.
  `SeverityBadge` paints a `SeverityBand` on the D1 scale via `lib/severity.ts`
  with the translated `common:severity.*` label (or a domain `label`).
- `card.tsx` — `Card` on the canonical `glass` surface (D5; `tone="nested"` for
  inner panels, `padding` none/compact/default, `interactive`; `as="button"`
  for a whole-card action such as a drill-down group card), `CardHeader`
  (`h2` section title by default, eyebrow, description, actions; the actions
  wrap below a title that no longer fits beside them), `CardTitle`,
  `CardBody`, `CardFooter`. `MotionCard` is `Card` driven by Framer Motion
  (the card is the animated element, no wrapper box). `cardClassName()` returns
  the same surface classes for a host that cannot be a `Card` (a router `Link`,
  a `TabPanel`, the root of a `state.tsx` state, a `form`, a conditional
  surface). There is no `.glass-card` class (#188): the UI ratchet holds
  `raw-glass-card` at zero outside this folder. Only a card that is an action
  (`as="button"`, a link host, a `RelatedRecordSummary` with an action) is
  `interactive`; a static card has no hover or focus affordance. A card's
  padding is one named `padding` step, never a `p-*` / `py-*` class on the card
  or beside `cardClassName()`; a card that only shows a state renders
  `EmptyState` / `LoadingState` / `ErrorState` inside `<Card padding="none">`,
  so the state `layout` owns the footprint (`card-padding-override`, hard zero).
  Every `Card` renders `data-slot="card"`, the stable test hook for a card
  surface (the `glass` utility also styles non-card surfaces).
- `related-record-summary.tsx` — `RelatedRecordSummary` (#188): the one
  presentation of a record linked to the record on screen. See **Related
  records** below.
- `inline-message.tsx` — `InlineMessage` banner (§4.10, AX-05): tone
  info/success/warning/danger/neutral; `danger` → `role="alert"`, other tones →
  `role="status"` (`live` overrides); optional named dismiss button.
- `tabs.tsx` — `TabList` / `TabPanel` on `hooks/useContentTabs` (D8): roving
  tabindex, Arrow/Home/End (disabled tabs skipped), one content-tab recipe
  (an underline tab strip on a `border-b` divider) for record detail and
  page-level panels alike, `size` `default` or the named `compact` density
  (dense widgets), optional icon and count per tab.
- `segmented-control.tsx` — `SegmentedControl` (#187): the segmented view
  control for a view setting or filter of the content already on screen (not
  a panel switch). A `role="group"` named by `aria-label` or `aria-labelledby`
  (required at the type level) of `aria-pressed` toggle buttons (`options`
  with `value`, `label`, `disabled`, `testId`; `value`, `onValueChange`, group
  `disabled`). Every enabled option is a Tab stop (Enter/Space activate);
  ArrowLeft/ArrowRight/Home/End move focus without selecting; `onValueChange`
  reports every activation, including the pressed option. `size` `default`
  (40px track, 32px/10px-radius options) or the named `compact` density (32px
  track). The selection is drawn from `aria-pressed` on tokens (`bg-accent`
  fill + `shadow-sm` on the `bg-nested/60` track, kept under hover) plus a
  non-colour cue, a 2px inset bar in the label colour under the selected
  label. Used by the register view
  switch, the Activity Log view modes, the language switch, the Risk/Control
  owner role filters, the KRI risk scope, the documentation tag filter, the
  Dashboard risk-level filter and the orphan owner department filter.
- `table.tsx` — presentational `Table` (named horizontal scroll region,
  `density`), `THead`, `TBody`, `TR`, `TH` (`scope="col"`, D14 header recipe,
  `onSort` → sort button + `aria-sort`), `TD`, and `TableRowButton` (named
  first-cell activation button). `SortableTable` renders these internally.
- `dialog.tsx` — `DialogShell` v2 (§4.11, D5): focus trap, Escape/backdrop
  close, opener restore; fixed `bg-popover` surface on a `bg-overlay` backdrop,
  purpose `size` (`confirm` 28rem · `standard` 32rem · `wide` 42rem ·
  `workspace` 48rem; default `confirm`; no caller `className`, so a caller cannot
  override the width), close guards `closeDisabled` / `isBusy` and an optional
  `dirtyGuard` (`useDirtyTaskGuard`). `DialogHeader` (h2 title on the shell's
  `titleId`, tone icon, close), `DialogBody`, `DialogFooter` (Cancel then the
  primary action, right-aligned), also as `DialogShell.Header/Body/Footer`.
  The v1 raw class props (`containerClassName`, `backdropClassName`,
  `contentClassName`) were removed in Phase 4; import from
  `@/components/ui/dialog`.
- `state.tsx` — page and region states (§4.15, DS-17, GAP-C-11): `layout`
  `page` / `section` / `inline`, no card surface of their own. `Spinner`
  (decorative, or announced with `label`), `Skeleton` (`bg-tint/10`,
  hidden), `LoadingState` (the label in a polite `role="status"` live region
  that never carries `aria-busy` and never sits inside a busy element, so it is
  announced; `aria-busy="true"` goes on the spinner/`skeleton` placeholder that
  stands in for the loading content, `data-loading-placeholder`; a region that
  keeps its content mounted while refetching sets `aria-busy` on that content
  container and keeps status text outside it), `EmptyState` (`kind` `no-data`/`no-results`, `action`),
  `ErrorState` (`role="alert"`, `variant` `block` or `banner` above stale data,
  `message`/`messageKey`, `onRetry` + `isRetrying`, extra `actions`) and
  `AccessDeniedState` (`descriptionKey` + `ns`, `headingLevel`, `live` for
  `role="alert"` when it replaces rows already on screen); `ErrorState`
  `headingLevel` puts a block title in the outline (`1` = the route `h1`). Every
  query-backed region renders exactly one of them or its data; an error never
  falls through to an empty state. `TableErrorState` and
  `pages/shared/ReadAccessDeniedState` are thin adapters/aliases over them.
- `MotionPreferences.tsx` — the app-wide `<MotionConfig reducedMotion="user">`
  (mounted once in `App.tsx`); see "Motion vocabulary".
- `toast.tsx` — toast primitives on `@radix-ui/react-toast` (§4.16, D9):
  `ToastProvider`, bottom-right `ToastViewport` (`z-toast`, F8 jumps to it), `Toast` on the
  `bg-popover` / `shadow-popover` surface with a tone icon
  (success/info/warning/danger), `ToastTitle`, `ToastDescription`,
  `ToastAction`, named `ToastClose`. `danger` is announced assertively, other
  tones politely. Feature code never renders these: it calls
  `useFeedback()` (`hooks/useFeedback.ts`) and `FeedbackProvider`
  (`contexts/FeedbackContext.tsx`, mounted once in `App.tsx`) renders the
  queue — default 5 s, `danger` 8 s, no auto-dismiss with an action, at most 3
  open.
- `ColorSwatch.tsx` — small square swatch for configurable colours (risk
  types); accepts only a `#rrggbb` value, otherwise paints `toneClassName`;
  decorative unless given a `title`.
- `RiskTypeBadge.tsx` — risk-type label with its configured `ColorSwatch`.
- `MetricGaugeSvg.tsx` — decorative (`aria-hidden`) linear gauge with a value
  pointer, zones and markers, behind the KRI and control gauge cards; the card
  renders the accessible value text.
- `ChartFrame.tsx` — the one chart wrapper (§4.15, GAP-D-11): a `figure` named
  by its translated `summary` (sr-only `figcaption`), an optional visually
  hidden data `table`, a visible text `legend` (swatch + label + value on the AA
  text tokens; `onLegendSelect` turns items into `aria-pressed` toggles, the
  keyboard path for segment filters) and one `EmptyState` when `isEmpty`. Not
  `role="img"`, so Recharts' keyboard layer and drill-down links stay
  reachable. Series colours come from `useChartTheme` / `lib/cssTokens.ts`.
- `CreatableCombobox.tsx` — `role="combobox"` text input with a suggestion
  listbox that also accepts a new free-text value; spread `Field`'s
  render-prop onto it.
- `SearchableEntitySelect.tsx` — link picker with a server-driven search box
  for large entity directories (link sections, ownership pickers).

## Related records

One summary for every linked record (#188, UIC-11/12; audit §4.10): a Control's
risks, a Risk's controls / KRIs / vendors, a KRI's risk and a Vendor's risks /
controls / KRIs all render `RelatedRecordSummary`, through a domain adapter that
keeps the labels, tones and status meaning (`ControlGaugeCard`, `KRIGaugeCard`,
`VendorLinkedRiskCard`, the Control overview `LinkedRiskCard`, the Risk linked
vendors section and the KRI linked risk).

| Variant | Use | Frame |
| --- | --- | --- |
| `compact` (default) | a collection of linked records in a grid | `Card tone="nested" padding="compact"`, one column: identity, status row, description (3 lines), metadata rows, body, action slot |
| `expanded` | the primary single relationship (a KRI's risk) | `Card tone="nested" padding="default"`, at `lg` identity / description / body beside the metadata and action column |

Both variants share the slot rules, in reading order:

- **Identity (D1):** `kind` eyebrow caption, then the business `identifier` as
  its own element in the entity-identifier role (`ENTITY_IDENTIFIER_CLASS`, never
  a database id), then the title heading (`h3`; `h4` under a group `h3` such as
  an archived group) in the card-title role. The identifier is the card action's
  accessible description (`aria-describedby`) and is never part of the title, the
  heading or the action's accessible name. The heading may hold the action (a
  link or `button` inside it); a `button` never wraps the heading. Titles and
  identifiers wrap (`overflow-wrap:anywhere`); they are never truncated.
- **Status row:** the archived status first, then the domain `statuses` badges
  (`Badge` / `SeverityBadge` / `RiskTypeBadge` at the default `md` size, one
  wrapping row). Badges take a `tone`, never a colour class.
- **Metadata:** a `dl` (`dt` eyebrow, `dd` `text-sm font-semibold`, optional
  muted `detail` line): label and value on one row in `compact`, stacked in a
  two-up grid in `expanded`.
- **Body:** domain content such as a gauge, pushed to the bottom of a compact
  card so a row of cards aligns.
- **Action slot:** at most one primary action, a native `button`
  (`onActivate`, e.g. a quick view) or a router link (`href`), stretched over
  the card (`after:inset-0`) so the card is one keyboard stop without nested
  interactive content. Without a `label` the action is the title; with a
  `label` it is the visible action copy at the end of the card, named by the
  title and that copy. Section-level actions (link, manage links, create) stay
  in the section's `CardHeader` / footer and keep their capability gates.

Only a summary with an `action` is interactive (`Card interactive`: hover
surface and a title hover colour); a summary without one is static. Archived:
`archivedLabel` (the domain's translated lifecycle label) renders a neutral
`Badge` with the archive icon. An archived summary is never dimmed (no container
opacity) and its action stays enabled; archived is not disabled unless a
capability says so.

## Control geometry

The desktop control system uses one monotonic radius scale: 8, 10, 12, 14,
and 16px (`sm` through `2xl`), plus `full` for pills. Ordinary controls are
40px high with a 12px radius. Button's explicit compact and compact-icon
variants are 32px high with a 10px radius. Cards and dialogs use the 16px
radius. Callers should select a proven named variant instead of overriding
height or radius locally.

## Form primitive API conventions

Every form primitive (`Input`, `Textarea`, `NativeSelect`, `Checkbox`,
`Switch`, `RadioGroup`, `MultiSelect`) follows the same contract, covered by
the API-consistency block in
`tests/frontend/unit/src/components/ui/formControls.test.tsx`:

- **Refs:** forwarded to the native control; `MultiSelect` forwards to its
  trigger button and `RadioGroup` to its `fieldset` root.
- **`displayName`** equals the export name.
- **`className`** is merged with `cn` (tailwind-merge), so a caller class wins
  over the recipe class it conflicts with.
- **Size vocabulary:** `default` (40px) / `compact` (32px), shared through
  `inputVariants` by `Input`, `NativeSelect` and the `MultiSelect` trigger
  (tables use the same words for `density`). Checkbox, radio and switch have
  one size.
- **Tones:** colour meaning comes from `lib/tones.ts` (`Badge`,
  `InlineMessage`); controls carry no tone of their own, their invalid state
  follows `aria-invalid`.

## Selector decision table

| Need | Owner | Use |
| --- | --- | --- |
| Simple browser-native closed list used as a low-level interaction seam | `NativeSelect overlay` | Keep native semantics. The register toolbar's visually hidden Add-filter selector stays native because tests and keyboard activation rely on its stable value/change contract. |
| Short closed list on pre-auth, admin or simple filter forms where native behaviour matters | `NativeSelect` | Spread `Field`'s render-prop; options are `<option>` children. |
| Styled closed list from known options | `ThemedSelect` | Use with a visible `Field` label or an explicit `triggerAriaLabel`. |
| Several values from a known list | `MultiSelect` | Popover checkbox list with a count summary and removable chips; name it through `Field` or `triggerAriaLabel`. |
| Low-level Radix composition | `Select*` primitives | Use only when `ThemedSelect` cannot express the required composition; retain the default geometry and Field ARIA wiring. |
| Search or selection from a large entity directory | Existing domain search/select component | Reuse the domain owner rather than expanding `ThemedSelect` into a searchable abstraction. |
| Free-form creation mixed with selection | Creatable combobox work | Do not simulate this with a closed select; it belongs to the separately scoped combobox ticket. |

Status badges share the visual shell (`Badge`), not the vocabulary: domain
wrappers stay in their presentation modules and choose the tone and the
translated label, because status vocabulary, tone, and workflow meaning are not
interchangeable. Severity bands always go through `SeverityBadge`.

## Action vocabulary

One set of roles for every action row (#181 criterion 4, #186; audit §4.7
action-row contract). Pick the role from what the action does, never from the
emphasis wanted on one page; the variant follows the role:

| Role | `Button` | Where | Rules |
| --- | --- | --- | --- |
| Primary commit | `variant="accent"`, default size (40px), labelled | wizard Next / submit, form Save / Create, dialog confirm, the step a workflow card recommends now | At most one per action row, placed first in a header row and rightmost in a footer. A workflow card may move the commit to the step its state recommends (`isReadyForValidation ? 'accent' : 'outline'`); it never uses a tone variant for emphasis. |
| Leave a form | `variant="secondary"`, labelled | Cancel / Back in `DialogFooter`, `WizardFooter` and single-page form footers (Vendor form) | Left of the commit; never the commit's look. |
| Secondary action | `variant="outline"`, labelled, leading `size-4` icon | detail-header actions (`DetailEditButton`, New issue, Restore / Unarchive, Refresh), the other actions of a workflow card | Every ordinary detail action keeps a visible label. |
| Destructive | `variant="destructive"`, labelled | Archive, Delete, dialog `intent="destructive"` | Last in the row. |
| Compact utility | `size="compact"` (32px) or `size="iconCompact"` (32px icon-only) on `outline` / `ghost` | dialog close, clear a picked value, Retry / Refresh inside an `InlineMessage`, table row actions (`RowActionButton`) | Icon-only only here, always with a localized `aria-label` (enforced at the type level). |

`warning` and `success` are task tones, not emphasis: `warning` for the
break-glass enable confirm and `success` for KRI "Record value" and the
approval `approve` decision. Do not swap them in by workflow state. All roles
share the 12px radius (10px compact), `size-4` icons, the `focus-ring` focus,
`disabled` / `aria-disabled` opacity and the `isLoading` spinner with
`aria-busy`; button types (`type="submit"` only for the form's commit) and
capability gates stay with the caller. The rendered contract is covered by
`tests/frontend/e2e/ui-action-vocabulary.spec.ts`.

## Dialog widths

`DialogShell` takes one purpose `size` from a closed set (#189 criterion 5);
pick the purpose, never a width:

| `size` | Width | Purpose | Examples |
| --- | --- | --- | --- |
| `confirm` | 28rem | short confirmation or one decision | `ConfirmDialog`, break-glass enable |
| `standard` | 32rem | standard decision or short edit form | access edit, export, KRI value / correction, execution log, Risk Hub record forms, risk drill-down list |
| `wide` | 42rem | long edit form, record summary or search-and-pick | Edit KRI, quick views, issue quick create, link management, approval decision, destination launcher |
| `workspace` | 48rem | multi-section task with its own layout | questionnaire review, orphan resolution, embedded Control wizard |

`DialogShell` has no `className`: the shell owns the surface, its width and its
`max-h-[calc(100dvh-2rem)]`; `DialogBody` is the one scroll region between the
pinned header and footer (`data-dialog-body`), so a long form never pushes the
close button or the footer actions off a 1024×600 viewport. Layout inside the
dialog goes on `DialogBody` / `DialogFooter`; the body keeps its own `p-6`
padding (no caller padding override). The ratchet's
`dialog-width-override` pattern holds `className` on `DialogShell` at zero, and
`tests/frontend/e2e/ui-dialog-geometry.spec.ts` measures the widths, the body
scroll, footer reachability and the dialog states at 1024×600.

## View selectors: content tabs and segmented controls

Two presentation families (#187, audit §4.12, D8); pick by the interaction
contract, never by the look wanted on one route:

| Need | Use | Semantics |
| --- | --- | --- |
| Switch between panels of one record or one page (detail Overview / History, Admin / Settings / Risk Hub sections, Approvals queues, Activity Log entity, Dashboard views) | `TabList` + `TabPanel` | `tablist` / `tab` / `tabpanel`, roving tabindex, arrows move and activate; the selected tab follows the URL where the page uses `useContentTabQuery` |
| Change a view setting or filter of the content already shown (register table/grouped view, activity view mode, role filter, Dashboard risk-level filter, orphan owner department filter, language) | `SegmentedControl` | named `group` of `aria-pressed` buttons; no panels; options are 32px (compact 28px) with the 10px compact-control radius so the 40px group lines up with 40px controls |

The two families look different on purpose and share every token that is not
the selection itself: `text-sm font-semibold` (`text-xs` in `compact`), a
`size-4` icon then the label then the count `Badge`, hover as a `bg-tint/5`
tint with `text-foreground`, the `focus-ring`, and `disabled` at 50% opacity.
Selection differs by family and is never colour-only: a tab is selected by the
2px `border-accent` underline with `text-accent-text` on the `border-b` divider;
a segmented option by the `bg-accent` fill with `shadow-sm` inside the
`bg-nested/60` track plus a 2px inset bar in the label colour under the label.
Hover never paints or removes either selection: the selected tab keeps its
underline and `text-accent-text`, the selected option keeps its `bg-accent` fill.
`tests/frontend/e2e/ui-selector-families.spec.ts` measures both families (rest,
hover, selected, selected-while-hovered, keyboard focus) on real routes.

A tab panel that needs a surface puts a `Card` inside its `TabPanel`; the tab
strip itself is never framed. `KRIStatusWidget` uses the named `compact`
density because its tab strip sits inside a dashboard widget card.

A single on/off toggle (a compare mode) stays a `Button` with `aria-pressed`
drawn by `aria-pressed:` classes. Do not swap a pressed option's look in with
any `variant={selected ? … : …}` ternary (an accent, a tone such as `success`,
or a constant), a `variant={variantFor(selected)}` call, a conditional accent,
primary or foreground fill, or a `className` ternary with a computed branch
(`selected ? level.color : …`): the UI-consistency ratchet holds
`segmented-adhoc` at zero. Severity is not a segmented tone: the Dashboard
risk-level options keep their severity names as labels and draw the selection
with the shared recipe. `compact` is the only named density in either family;
a per-route variant needs a task reason recorded here.

## Typography roles

One role table (#185, audit §4.5, ADR-015 D6/D7); the visual recipe follows
the role, the element follows the document structure. Reuse these recipes and
owners instead of local size/weight combinations; nothing renders below 11px.

| Role | Element | Recipe | Owner |
| --- | --- | --- | --- |
| Page title | the route's one `h1` | `font-heading text-3xl font-bold tracking-tight text-foreground` (`PAGE_TITLE_CLASS`); the pre-auth `AuthFrame` card keeps its named `text-2xl` variant | `PageHeader`, `EntityDetailHeader` |
| Entity identifier | `span` before the title, then a named `·` separator; on a related-record card its own element before the card title, and the accessible description of the card action the title names | `text-sm font-bold text-muted-foreground`, `break-all` (`ENTITY_IDENTIFIER_CLASS`); never concatenated into the title, never a numeric database id | `EntityDetailHeader` `identifier`, `RelatedRecordSummary` `identifier` |
| Section title | `h2` | `font-heading text-xl font-semibold text-foreground` (`SECTION_TITLE_CLASS`) | `CardHeader` / `DetailSection`, `CardTitle as="h2"` (form steps, divider labels) |
| Card / subsection title | `h3` (`h4` under a group `h3`), or the name inside a whole-card `button` (no heading allowed there) | `font-heading text-base font-semibold text-foreground` (`CARD_TITLE_ROLE_CLASS`) | `CardHeader titleAs="h3"`, `CardTitle as="h3"`; subgroup titles inside a section (draft / archived groups, register-link lanes, derived blocks) and linked-record card titles |
| Field label (form control, incl. required) | `label` | `text-sm font-medium leading-none text-foreground`; `required` adds the aria-hidden `*` at the same size, never an 11px or uppercase label | `Field` / `Label` |
| Eyebrow label / overline (section kicker, card caption, KPI or chart caption) | `p`, `span`, never a heading | `.text-eyebrow` (11px / 600 / uppercase / `tracking-wide` / muted) | `CardHeader` `eyebrow` |
| Field label (read-only value) | `dt` | `.text-eyebrow`, as an eyebrow label over its value | `DetailField` |
| Field value | `dd`, `p` | `text-sm text-foreground` | `DetailField` |
| Operational timestamp (freshness, history entry, last activity) | `time` | `text-xs font-medium text-muted-foreground` (12px, sentence case), never `.text-eyebrow` | `DashboardHeader` freshness, `HistoryTimeline` |
| Supporting metadata | `span`, `p`, `time` | `text-sm font-medium text-muted-foreground` in a header metadata row, else `text-xs text-muted-foreground`; page and record descriptions stay at body size in `font-medium text-muted-foreground` | `EntityDetailHeader` `metadata` / `description`, `PageHeader` `description` |
| Chart annotation (legend, axis tick, reference label) | `li`, SVG `text` | `text-xs font-medium text-muted-foreground`; values `font-semibold tabular-nums text-foreground` | `ChartFrame` legend, `useChartTheme` |

ADR-015 D6 allows 11px in two places only: eyebrow labels through the one
`.text-eyebrow` utility, and the `Badge` `sm` size. The eyebrow role is a short,
static, non-interactive caption or overline that sits above or beside the content
it names: a section or card kicker, a KPI or chart caption, and the read-only field
label (a `DetailField` `dt`, or the same caption over a read-only value) in a dense
`dl` grid, where the uppercase eyebrow separates caption from value without a
heavier weight or extra row height. Labels that name a form control (including a
group label referenced by `aria-labelledby`), required markers and operational
timestamps are not eyebrows: they use the field-label and operational-timestamp
roles above, at 12px or more in sentence case (#181 criterion 3). The
UI-consistency ratchet holds `<time>` elements styled with `.text-eyebrow` at zero
(`time-eyebrow`).

A heading names the content below it, so it takes the section or card /
subsection title role; an eyebrow is a caption and is never a heading element.
The UI-consistency ratchet's `heading-eyebrow` pattern counts an `h1`–`h6`,
`CardTitle` or `role="heading"` element carrying `.text-eyebrow` or the
`uppercase` utility (the hand-rolled `text-xs … uppercase` caption look-alike)
and is a hard zero everywhere, dialogs, dashboard, history and approval queues
included; ESLint mirrors it on class literals. Dialog and panel subsection
headings take the card / subsection title role; a caption over a read-only value
is a `dt` eyebrow.

The element follows the outline and the recipe follows the role, so the recipes
are exported for titles whose element is not a `CardTitle`: `PAGE_TITLE_CLASS`
and `ENTITY_IDENTIFIER_CLASS` (`components/layout/PageHeader`) and
`CARD_TITLE_ROLE_CLASS` (`card.tsx`; an `h4`/`h5` subsection heading, or the
name inside a whole-card `button`). `SECTION_TITLE_CLASS` is the recipe
`CardTitle as="h2"` applies; section titles use `CardTitle` or `CardHeader`
rather than the constant. A heading never
sits inside a `button`: a whole-card `button` (`Card as="button"`, such as a
drill-down group card) names itself with a `span` in the card-title recipe, while
a linked-record card (`RelatedRecordSummary`, incl. `ControlGaugeCard` and
`KRIGaugeCard`) keeps its title heading and places the stretched action inside it.

**Card header spacing.** `CardHeader` owns the gap to the card body: 16px by
default, or `divider` for a header row separated by a rule (`border-b`, 16px
under the title, 24px to the body), or `inset` for the header row of a
`padding="none"` card whose body runs edge to edge (a table): the header carries
the card's 24px padding and the rule itself. A header that is the last child of
its container keeps no trailing margin. The Risk, Control and KRI overview
summary cards use `divider`; `DetailSection` field groups (Vendor, Process,
Asset, Threat) and the Dashboard chart and committee cards use the default.
Callers do not add margin, padding or `border-b` to a `CardHeader` (the UI
ratchet's `card-header-spacing` holds this at zero); a card that stacks its body
with `gap-*` or `space-y-*` lets the header's own margin set the first gap.

**Entity detail header.** `EntityDetailHeader` is the one header of the eight
business detail families (Risk, Control, KRI, Issue, Process, Asset, Vendor,
Threat) and Department. One wrapping contract holds for every slot: the
identifier, `h1`, title adornment and `statuses` share one wrapping row; then the
`metadata` row (one `span` per value, separated by the row gap, never joined
into one string), the `description` (body size, authored line breaks kept), the
`supplementary` badges, and the `actions` row, which moves beside the title
column at `xl` and otherwise wraps below it. Every slot wraps long EN/CS words
(`overflow-wrap: anywhere`) and every capability-allowed action stays rendered
and reachable; an action is never hidden to make the header fit. Only Risk
(`risk_id_code`), Process (`f_code`), Vendor (`registration_id`) and Department
(`code`) have a business identifier; Control, KRI, Issue, Asset and Threat
render none rather than a database id.

**Admin workbench header.** The admin workbench routes (`/admin`, `/risk-hub`,
`/users`, `/settings`, `/governance`) render the standard `PageHeader`: the same
`h1` recipe as every other route, with an optional decorative icon tile. No
compact workbench title variant exists: the Admin console panels (Health, Logs,
Audit, Sessions and their scheduler / outbox / log-setting cards) use the section
and card title roles like every detail page. Route identity alone is not a
reason for different title styling; a future compact variant must be named here
with the task it serves. Compactness in a workbench comes from the named
`compact` table density and card padding, not from the titles.

Use sentence case for ordinary headings; keep domain-required labels and
canonical values as written. KPI values are `<p>`, never headings. Chart
annotations follow **Charts and tables** below, and dialog titles
(`DialogHeader`, `font-heading text-lg font-semibold`) to #189.

## Charts and tables

One frame per chart and two table presentations (#190, audit §4.13/§4.15,
ADR-015 D6/D8). Domain modules keep their data, series meaning, order,
aggregation and drill-downs; these rules own only the presentation.

**Chart frame.** Every chart renders through `ChartFrame`: the card title comes
from the caller's `CardHeader`/`CardTitle`, the frame adds the translated
`summary`, the visually hidden data `table`, the visible text `legend` and one
`EmptyState` when there is nothing to plot. Axis ticks and reference-line
labels take `chartAnnotationText(fill)` from `useChartTheme` (the chart
annotation role, `CHART_ANNOTATION_FONT_SIZE` = 12px / 500, the same recipe as
the legend); tooltips take `getChartTooltipProps(chartTheme)`
(`components/dashboard/chartTooltip.ts`). A chart never declares its own font
size, and the UI ratchet holds numeric inline sizes below 11px at zero
(`micro-font-inline`). A value axis sizes itself to its tick labels
(`YAxis width="auto"`, no negative plot margin), so large formatted values are
never pushed out of the plot. Plot heights differ by task; charts that sit in one row
share the card header and legend position, not an identical height.

**Table presentations.** `Table density` (and `SortableTable density`) has
exactly two values:

| Presentation | `density` | Cell padding | Use when |
| --- | --- | --- | --- |
| Default register | `default` (the default) | `px-6 py-4` | the list is the page's task: registers, a full-page record list with filters and pagination, an editable record list with row actions |
| Compact contextual / operational | `compact` | `px-4 py-3` | the table supports another task on the page: a dashboard or committee summary, derived or related records inside a detail, an admin workbench table, a history list |

Both presentations share the `TH` header recipe (`TABLE_HEADER_CLASS`), the
row separators and hover, `align` for numeric and status cells, sort buttons
with `aria-sort`, `TableRowButton` for row activation, the named
keyboard-scrollable region with its continuation cue, and pagination outside
the table. Loading, empty and error content comes from the caller's request
outcome (`SortableTable` or `state.tsx`); the frame never shows a placeholder
value. A compact table stays a native `table`.

**Caller matrix.** The bounded set of chart and table callers and the
presentation each one uses:

| Area | Charts (all in `ChartFrame`) | Tables |
| --- | --- | --- |
| Dashboard summaries | Issues row: `IssueAgingChart` (bar), `OpenIssuesBySeverityChart` (pie + value legend); Control analytics: `CategoryBreakdownCharts` (donuts, legend items toggle the segment filter) | `DepartmentTable`: compact |
| Dashboard trends | `ControlTrendChart`, `RiskTrendChart`, `KRIBreachHistoryChart` (line/area + legend) | — |
| Dashboard matrices | `RiskDistributionMatrix`: a 5×5 grid of named cells with a band legend (not Recharts; D1 colours, cells keep their text label) | — |
| ICT committee dashboard | `IctCommitteeExecutiveSummarySection` bar charts | committee metric, top-risk and top-vendor tables: compact |
| KRI and Risk history | `HistoryTrendChart` in `KRIDetailHistoryTab` (area, min/max reference labels in the annotation role) | `QuestionnaireHistoryTable` (Risk detail): compact |
| Shared register tables | — | `RegisterListShell` → `SortableTable`, `AuditTrailPage`, Vendor contracts and sub-outsourcing record lists: default |
| Process related tables | — | `ProcessDetailPage` derived transitive vendor links (and the same derived table in `VendorDerivedSection`): compact |
| Admin operational tables | — | `UsersTable`, `RolesTable`, the Departments, Risk types, Approval scenarios and Risk questionnaires panels, `AuditLogsTable`, `LogsPanel`, `SessionsTable`, `OrphanedItemsTable`: compact |

A new chart or table joins the row of its area and takes that row's
presentation; a different presentation needs a task reason recorded here.

## Scoped states

Every query-backed region renders exactly one outcome at the footprint of what
is missing (#191, UIC-16). The request owner (`useDetailQuery`,
`resolveCollectionOutcome`, a widget's own request) decides the outcome; the
primitives in `state.tsx` only present it, so there is no second async-state
manager.

| Outcome | Primitive | Semantics |
| --- | --- | --- |
| First load | `LoadingState` (spinner, or a `skeleton` shaped like the expected content) | label in a polite `role="status"`; the placeholder is `aria-busy` |
| Genuine empty (nothing exists yet) | `EmptyState kind="no-data"` | `role="status"`; a static block of a record already loaded (an empty sub-list under its heading) passes `live={false}` and is plain content |
| No matches (filters or search) | `EmptyState kind="no-results"` | `role="status"` |
| Denied / unavailable (403; 404 where the read contract conflates them) | `AccessDeniedState` | silent on first render, `live` when it replaces content already shown; never Retry |
| Error without data | `ErrorState` (`variant="block"`) | `role="alert"` + Retry scoped to the failed request |
| Stale with error (refresh failed, data retained) | `ErrorState variant="banner"` above the retained data | `role="alert"` + Retry; the data stays |
| Success / unknown mutation outcome | the mutation owner's `InlineMessage` or toast (`useFeedback`) next to the initiating action | owned by `lib/governedMutationOutcome` |

**Footprint follows absence.** `layout="page"` only when the whole route has
nothing to show (first load or unavailable record of a detail page,
`DetailLoadUnavailableState`, the Dashboard overview); it carries the route
`h1` through `ErrorState headingLevel={1}` (the layout's route-focus target),
which takes the one page-title role (`PAGE_TITLE_CLASS`, the same rendered
type as the record's own `h1`). Where the route keeps its `PageHeader` `h1`
(the Dashboard overview failure), the page-level state title stays a
`text-xl` paragraph under it, deliberately: it is not a second page title.
Every detail route (Issue, Process, KRI, Vendor) shows its first load as the
same labelled page spinner (`LoadingState layout="page"`, "Loading KRI
data…"); the KRI route's former unlabelled two-block skeleton was dropped on
purpose, as it matched neither the overview layout nor the other routes. A
`skeleton` is for a region whose shape is known (a table or chart body).
`layout="section"` replaces one card's body and sits inside that card's
`Card`, never as a second card, so sibling sections stay visible.
`layout="inline"` is a row inside a block that keeps its heading (an empty
sub-list, a comparison that needs two entries). Inline pending stays on the
action that started it (`Button isLoading`, `ErrorState isRetrying`): Retry
keeps focus while busy and the state never moves focus itself.

**One announcement per change.** A state is one live region; do not wrap it
in another `role="status"`/`role="alert"` or repeat its text in a toast. A
block that is simply part of a record rendered once (the Issue overview's "No
linked entities." / "No exceptions recorded.", a derived transitive table with
no rows) is not a change and is not announced: `EmptyState live={false}`.
Domain copy (`detail_load.*`, `kris:overview.linked_risk_unavailable`, …) is
passed in; a failed or restricted read is never rendered as empty or zero.

## Motion vocabulary

Motion clarifies an interaction; content is never held behind it (#191,
UIC-17). The durations are the Tailwind `transitionDuration` tokens, and
Framer uses the same values through `lib/motion.ts`
(`MOTION_DURATION_MS`, `motion.test.tsx` keeps them equal).

| Name | CSS | Framer (`useMotionTransition`) | Purpose |
| --- | --- | --- | --- |
| Colour feedback | `transition-colors duration-fast` (pointer/focus) or `duration-base` (cards, rows) — `duration-base` is the default | — | hover, focus and selected colour of a control, card or link |
| Movement feedback | `transition-[transform,opacity]` or the specific properties (`transition-[color,transform,translate]`), `duration-base`; the `interactive-card` hover lift is the `slow` value (300ms) | `whileHover` / `whileTap` transforms | a card lift (`interactive-card`, `motion-safe:hover:-translate-y-1`), an arrow nudging toward its destination, matrix-cell press |
| Disclosure | `transition-opacity duration-fast` for a reveal | `disclosure` (200ms) | a panel opening to its height (Dashboard filters, an approval row's proposed changes, the link confirmation panel), filter chips or activity entries appearing/leaving, a focus-revealed affordance |
| Overlay | — | `overlay` (backdrop opacity, 200ms) and `surface` (dialog 95 %→100 % scale, 10px rise, 200ms) | dialogs (`DialogShell`), the Control risk-fetch busy overlay |
| Value change | — | `valueChange` (300ms) | a gauge pointer (`MetricGaugeSvg`) or a Risk Committee exposure bar moving to a new reading (each mounts at its value, `initial={false}`); a value that must read at once takes `INSTANT_TRANSITION` (ICT ROI readiness bars, the sub-outsourcing tree indent) |
| Page / section entrance | none | none | sections render in place once their data is ready; no `delay`, stagger or slide-in (UI ratchet `motion-delay`, `style-delay`, `css-delay`) |

`transition-all` is banned (ratchet hard zero and ESLint); name the
properties that carry the feedback. A longer or different transition needs an
interaction purpose recorded beside it. Framer timing comes only from
`lib/motion.ts` (`useMotionTransition(name)` or `INSTANT_TRANSITION`): a
numeric `duration:` literal in any other file that imports Framer Motion fails
the UI ratchet (`motion-duration`, hard zero). Gesture feedback
(`whileHover` / `whileTap`) keeps Framer's default spring; it is a transform,
so `MotionConfig` drops it under reduced motion.

**Reduced motion.** `index.css` removes every CSS animation and transition
under `prefers-reduced-motion: reduce`; `MotionPreferences` (`components/ui/MotionPreferences.tsx`, mounted in `App.tsx`) sets
`<MotionConfig reducedMotion="user">`, which drops Framer transforms, and
`useMotionTransition` makes the named Framer transitions instant (opacity and
height included). An instant transition still paints the `initial` pose for
one frame, so the dialog and the height disclosures pass `initial={false}` when
`usePrefersReducedMotion()` is true and mount at their final pose. A spinner then stands still beside its unchanged
`role="status"` label, so no state or action depends on motion
(`tests/frontend/e2e/ui-reduced-motion.spec.ts`).

**Hover reveals.** Essential action copy is always visible: the KRI
linked-Risk card keeps "View complete risk analysis" on screen and only
underlines it on hover or focus. Two decorative reveals remain, each also
shown on keyboard focus: the documentation heading `#` permalink
(`DocumentationMarkdown`, `focus-visible`/`group-focus-within`; the heading
itself is the content) and the Department table's quick-action tooltip
(`departmentTablePresentation`, `aria-hidden`, repeating the icon button's
accessible name on `group-focus-within`).

## Notes

Keep this README updated when responsibilities or structure in this folder change.
