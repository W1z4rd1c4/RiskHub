import { useEffect, useRef, type RefObject } from 'react';
import { useLocation } from 'react-router-dom';

interface RowPosition {
    source: string;
    destination: string;
    href: string;
    key: string;
    mainTop: number;
    tableTop: number;
    tableLeft: number;
    rowY: number;
}

const ROW = '[data-register-row]';
const LINK = 'a[data-row-detail]';
const VIEWPORT = '[data-table-viewport]';

/** Capture only ordinary same-tab record navigation, including the row click shortcut. */
function capture(event: MouseEvent, main: HTMLElement, source: string): RowPosition | null {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey
        || !(event.target instanceof Element)) return null;
    const row = event.target.closest<HTMLElement>(ROW);
    const link = row?.querySelector<HTMLAnchorElement>(LINK);
    if (!row?.dataset.registerRow || !link || !main.contains(row)) return null;
    if (!link.contains(event.target) && event.target.closest('a,button,input,select,textarea,[role="button"]')) return null;
    const viewport = row.closest<HTMLElement>(VIEWPORT);
    return {
        source,
        destination: link.pathname,
        href: link.getAttribute('href') ?? '',
        key: row.dataset.registerRow,
        mainTop: main.scrollTop,
        tableTop: viewport?.scrollTop ?? 0,
        tableLeft: viewport?.scrollLeft ?? 0,
        rowY: link.getBoundingClientRect().top - main.getBoundingClientRect().top,
    };
}

/** Wait for the matching row, including asynchronously loaded data-quality results. */
function restore(main: HTMLElement, position: RowPosition) {
    let frame = 0;
    const observer = new MutationObserver(schedule);
    const timeout = window.setTimeout(cancel, 5000);
    const interactions = ['keydown', 'pointerdown', 'wheel', 'touchstart'] as const;
    function cancel() {
        observer.disconnect();
        window.clearTimeout(timeout);
        window.cancelAnimationFrame(frame);
        for (const type of interactions) document.removeEventListener(type, cancel, true);
    }
    function schedule() {
        window.cancelAnimationFrame(frame);
        frame = window.requestAnimationFrame(() => {
            const row = Array.from(main.querySelectorAll<HTMLElement>(ROW))
                .find((element) => element.dataset.registerRow === position.key);
            const link = row?.querySelector<HTMLAnchorElement>(LINK);
            if (!link || link.getAttribute('href') !== position.href || !link.getClientRects().length) return;
            cancel();

            // Route focus may have moved to the new heading during loading. Respect
            // any other focus, including a modal opened while waiting for the row.
            const active = document.activeElement;
            if (active && active !== document.body && active !== main && !active.matches('[data-page-title]')) return;
            const viewport = link.closest<HTMLElement>(VIEWPORT);
            if (viewport) {
                viewport.scrollTop = position.tableTop;
                viewport.scrollLeft = position.tableLeft;
            }
            main.scrollTop = position.mainTop;
            const bounds = main.getBoundingClientRect();
            main.scrollTop += link.getBoundingClientRect().top - bounds.top - position.rowY;
            link.focus({ preventScroll: true });
            const rect = link.getBoundingClientRect();
            const top = viewport?.querySelector('thead')?.getBoundingClientRect().bottom ?? bounds.top;
            const bottom = viewport?.getBoundingClientRect().bottom ?? bounds.bottom;
            if (rect.top < Math.max(bounds.top, top) || rect.bottom > Math.min(bounds.bottom, bottom)) {
                link.scrollIntoView({ block: 'center', inline: 'nearest' });
            }
        });
    }
    for (const type of interactions) document.addEventListener(type, cancel, { capture: true, passive: true });
    observer.observe(main, { childList: true, subtree: true });
    schedule();
    return cancel;
}

/**
 * Keep a short trail in the mounted shell so returning through a relationship
 * restores the link and then the original register row. Require an exact URL
 * match on every return. No search terms or row keys are persisted.
 */
export function useRecordReturnFocus(mainRef: RefObject<HTMLElement | null>) {
    const { pathname, search, hash } = useLocation();
    const previousPath = useRef(pathname);
    const trail = useRef<RowPosition[]>([]);

    useEffect(() => {
        const previous = previousPath.current;
        previousPath.current = pathname;
        const main = mainRef.current;
        if (!main) return;
        const source = pathname + search + hash;
        const saved = trail.current.at(-1);
        let stop: (() => void) | undefined;
        if (saved && saved.source === source && saved.destination === previous) {
            trail.current.pop();
            stop = restore(main, saved);
        } else if (saved && pathname !== saved.destination) {
            trail.current = [];
        }

        function remember(event: MouseEvent) {
            if (!main) return;
            const next = capture(event, main, source);
            if (next) trail.current = [...trail.current.slice(-7), next];
        }
        main.addEventListener('click', remember, true);
        return () => {
            main.removeEventListener('click', remember, true);
            stop?.();
        };
    }, [mainRef, pathname, search, hash]);
}
