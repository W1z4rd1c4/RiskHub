import { describe, expect, it } from 'vitest';
import { resources } from '@/i18n/allResources';

/**
 * #181 criterion 3/4, #186: ordinary English action labels (buttons, links, menu actions) and
 * dialog titles use sentence case ("Request exception", not "Request Exception"; ui README
 * "prefer sentence case"). Acronyms (KRI, CSV, DORA, ICT), codes (F-code, L0/L1/L2) and the
 * proper nouns in PROPER_NOUNS stay as written; a capital after a sentence end starts a new
 * sentence. Czech copy already uses sentence case and has no capitalised-noun convention to check.
 */

/** Keys whose value is an action label or a dialog title. */
const ACTION_KEY = new RegExp(
    [
        String.raw`(^|\.)(actions|buttons|cta)\.`,
        String.raw`(^|\.)(add|link|create|save|new|request|edit|delete|remove|view|open|manage|export|download|upload|submit|cancel|archive|restore|unarchive|assign|approve|reject|send|start|mark|record|back_to|go_to|reset|clear|apply|close|confirm|select|resolve|refresh|update|log|retry|set|continue|sign|invite|resend|revoke|generate|import|duplicate|preview|print|dismiss|accept|decline|escalate|review|publish|schedule|reopen|change|run|go|show|hide|enable|disable|complete|finish|next|previous|back|search|filter|test|verify|attach|copy|load)(_[a-z0-9_]+)?$`,
        String.raw`(^|\.)(dialogs?|modals?|[a-z_]+_(dialog|modal))\.([a-z_]+_)?title$`,
    ].join('|'),
);

/** Outcome and help copy under an action-like key: sentences, not labels. */
const NOT_A_LABEL = /(^|\.)errors?\.|_(failed|error|success|confirm|description|hint|help|message|exists|warning|blocked)$/;

/** Proper nouns that keep their capital inside a sentence-case label. */
const PROPER_NOUNS = new Set(['Microsoft', 'Entra', 'I']);

/** CONTEXT.md glossary roles and bodies that are written as names. */
const DOMAIN_TERMS = [
    'Control Owner', 'Risk Owner', 'Process Owner', 'Business Owner', 'ICT Owner', 'Outsourcing Owner',
    'Threat Steward', 'Risk Committee', 'ICT Committee', 'Register of Information', 'Critical or Important Function',
];

const LETTER = /\p{L}/u;

/** The capitalised words of `value` that sentence case would lower-case (empty when compliant). */
function titleCaseWords(value: string): string[] {
    let text = value.replace(/\{\{[^}]*\}\}/g, 'x');
    for (const term of DOMAIN_TERMS) text = text.split(term).join('x');
    const offenders: string[] = [];
    let sentenceStart = true;
    for (const token of text.split(/\s+/)) {
        const word = token.replace(/^[^\p{L}\d]+|[^\p{L}\d]+$/gu, '');
        if (LETTER.test(word)) {
            const isCode = /\d/.test(word) || /^\p{Lu}[^\p{Ll}]/u.test(word) || /\p{Ll}\p{Lu}/u.test(word);
            if (!sentenceStart && /^\p{Lu}\p{Ll}/u.test(word) && !isCode && !PROPER_NOUNS.has(word)) {
                offenders.push(word);
            }
            sentenceStart = false;
        }
        if (/[.!?:]$/.test(token.replace(/[)"'”’]+$/, ''))) sentenceStart = true;
    }
    return offenders;
}

function findTitleCaseActionLabels(tree: unknown, prefix = ''): string[] {
    if (!tree || typeof tree !== 'object' || Array.isArray(tree)) return [];
    const found: string[] = [];
    for (const [key, value] of Object.entries(tree as Record<string, unknown>)) {
        const path = prefix ? `${prefix}.${key}` : key;
        if (typeof value === 'string') {
            if (ACTION_KEY.test(path) && !NOT_A_LABEL.test(path) && titleCaseWords(value).length > 0) found.push(`${path}: ${value}`);
        } else {
            found.push(...findTitleCaseActionLabels(value, path));
        }
    }
    return found;
}

describe('sentence-case action labels (#181, #186)', () => {
    it('flags seeded title-case action labels and dialog titles', () => {
        expect(findTitleCaseActionLabels({
            actions: { request_exception: 'Request Exception', ok: 'Request exception' },
            links: { link_existing: 'Link Existing', add_risk: 'Add risk' },
            settings: { save_changes: 'Save Changes' },
            dialogs: { approve_title: 'Approve Request' },
            reason_modal: { title: 'Reason for Archiving' },
            fields: { name: 'Display Name' },
            errors: { save_failed: 'Saving the Risk failed.' },
        })).toEqual([
            'actions.request_exception: Request Exception',
            'links.link_existing: Link Existing',
            'settings.save_changes: Save Changes',
            'dialogs.approve_title: Approve Request',
            'reason_modal.title: Reason for Archiving',
        ]);
    });

    it('keeps acronyms, codes, proper nouns, placeholders and new sentences', () => {
        expect(titleCaseWords('Export summary CSV')).toEqual([]);
        expect(titleCaseWords('View all KRIs')).toEqual([]);
        expect(titleCaseWords('Search F-code, L0/L1/L2 name')).toEqual([]);
        expect(titleCaseWords('Continue with Microsoft')).toEqual([]);
        expect(titleCaseWords('Open {{Name}} details')).toEqual([]);
        expect(titleCaseWords('Failed to save. Please try again.')).toEqual([]);
        expect(titleCaseWords('-- Select Department --')).toEqual(['Department']);
        expect(titleCaseWords('Link to risk (Optional)')).toEqual(['Optional']);
        expect(titleCaseWords('Edit as Control Owner (requires approval)')).toEqual([]);
        expect(titleCaseWords('Cancel {{name}} ({{email}}). Existing links stop.')).toEqual([]);
    });

    it('holds every English action label and dialog title in sentence case', () => {
        const offenders = Object.entries(resources.en).flatMap(([namespace, tree]) =>
            findTitleCaseActionLabels(tree).map((entry) => `${namespace}:${entry}`));
        expect(offenders).toEqual([]);
    });
});

/** Keys whose value is a loading status label (`loading.*`, `*.loading`, `*.loading_*`). */
const LOADING_KEY = /(^|\.)loading(\.[a-z0-9_]+$|$|_[a-z0-9_]+$)/;

function flatten(tree: unknown, prefix = ''): Array<[string, string]> {
    if (!tree || typeof tree !== 'object' || Array.isArray(tree)) return [];
    return Object.entries(tree as Record<string, unknown>).flatMap(([key, value]) => {
        const path = prefix ? `${prefix}.${key}` : key;
        return typeof value === 'string' ? [[path, value] as [string, string]] : flatten(value, path);
    });
}

const trailingEllipsis = (value: string) => (value.endsWith('…') ? '…' : value.endsWith('...') ? '...' : '');

/**
 * #191 (C2-g2): a loading status label is English sentence case, and its English and Czech values
 * close the same way (both with the same ellipsis, or both without one).
 */
function findLoadingLabelIssues(en: unknown, cs: unknown): string[] {
    const czech = new Map(flatten(cs));
    return flatten(en).flatMap(([path, value]) => {
        if (!LOADING_KEY.test(path)) return [];
        const issues: string[] = [];
        if (titleCaseWords(value).length > 0) issues.push(`${path}: title case "${value}"`);
        const other = czech.get(path);
        if (other !== undefined && trailingEllipsis(other) !== trailingEllipsis(value)) {
            issues.push(`${path}: ellipsis "${value}" vs "${other}"`);
        }
        return issues;
    });
}

describe('loading status labels (#191)', () => {
    it('flags seeded title-case loading labels and EN/CS ellipsis mismatches', () => {
        expect(findLoadingLabelIssues(
            { loading: { kri_data: 'Loading KRI Data', named: 'Loading {{name}}…', ok: 'Loading KRI data…' }, detail: { loading: 'Loading issue data' } },
            { loading: { kri_data: 'Načítání dat KRI...', named: 'Načítání: {{name}}…', ok: 'Načítání dat KRI…' }, detail: { loading: 'Načítání dat nálezu…' } },
        )).toEqual([
            'loading.kri_data: title case "Loading KRI Data"',
            'loading.kri_data: ellipsis "Loading KRI Data" vs "Načítání dat KRI..."',
            'detail.loading: ellipsis "Loading issue data" vs "Načítání dat nálezu…"',
        ]);
    });

    it('keeps every loading label in sentence case with matching EN/CS ellipses', () => {
        const offenders = Object.entries(resources.en).flatMap(([namespace, tree]) =>
            findLoadingLabelIssues(tree, (resources.cs as Record<string, unknown>)[namespace]).map((entry) => `${namespace}:${entry}`));
        expect(offenders).toEqual([]);
    });
});
