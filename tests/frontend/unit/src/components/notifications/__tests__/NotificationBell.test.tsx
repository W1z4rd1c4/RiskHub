import { act, useState } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { HttpResponse, http } from 'msw';
import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';

import { NotificationBell } from '@/components/notifications/NotificationBell';
import i18n from '@/i18n';
import type { Notification } from '@/types/notification';
import { server } from '@test/mocks/server';
import { expectLabelInName } from '@test/labelInName';

const linkedUnread: Notification = {
    id: 202,
    type: 'issue_due_soon',
    title: 'Issue due soon',
    message: 'Issue remediation deadline is approaching.',
    resource_type: 'issue',
    resource_id: 77,
    is_read: false,
    created_at: '2026-04-07T10:00:00Z',
    expires_at: null,
};

let readRequests = 0;
let unreadRequests = 0;
let markAllRequests = 0;

function LocationDisplay() {
    const location = useLocation();
    return <div data-testid="location">{location.pathname}</div>;
}

function BellHarness({ item = linkedUnread }: { item?: Notification }) {
    const [count, setCount] = useState(item.is_read ? 0 : 1);
    return (
        <>
            <NotificationBell unreadCount={count} onUnreadCountChange={setCount} />
            <output aria-label="Unread count">{count}</output>
        </>
    );
}

function installHandlers(item: Notification = linkedUnread) {
    server.use(
        http.get('*/api/v1/notifications', () => HttpResponse.json({
            items: [item],
            total: 1,
            skip: 0,
            limit: 10,
            unread_count: item.is_read ? 0 : 1,
        })),
        http.post(`*/api/v1/notifications/${item.id}/read`, () => {
            readRequests += 1;
            return HttpResponse.json({ unread_count: 0 });
        }),
        http.post(`*/api/v1/notifications/${item.id}/unread`, () => {
            unreadRequests += 1;
            return HttpResponse.json({ unread_count: 1 });
        }),
        http.post('*/api/v1/notifications/read-all', () => {
            markAllRequests += 1;
            return new HttpResponse(null, { status: 204 });
        }),
    );
}

/** The bell's name also carries the unread count (AX-14), e.g. "Notifications, 2 unread". */
function bellName() {
    return new RegExp(`^${i18n.t('notifications:aria.bell')}`);
}

async function openBell() {
    const user = userEvent.setup({ delay: null });
    await user.click(screen.getByRole('button', { name: bellName() }));
    await screen.findByText(linkedUnread.title);
    return user;
}

describe('NotificationBell read-state controls', () => {
    beforeEach(async () => {
        readRequests = 0;
        unreadRequests = 0;
        markAllRequests = 0;
        await i18n.changeLanguage('en');
        installHandlers();
    });

    afterAll(async () => {
        await i18n.changeLanguage('en');
    });

    it('exposes the popover state on the bell and names the panel (AX-10)', async () => {
        render(<MemoryRouter><BellHarness /></MemoryRouter>);

        const bell = screen.getByRole('button', { name: bellName() });
        expect(bell).toHaveAttribute('aria-haspopup', 'dialog');
        expect(bell).toHaveAttribute('aria-expanded', 'false');
        expect(bell).not.toHaveAttribute('aria-controls');

        const user = await openBell();
        expect(bell).toHaveAttribute('aria-expanded', 'true');
        const panel = screen.getByRole('dialog', { name: i18n.t('notifications:title') });
        expect(bell).toHaveAttribute('aria-controls', panel.id);

        await user.click(screen.getByRole('button', { name: 'Close' }));
        expect(bell).toHaveAttribute('aria-expanded', 'false');
    });

    it('does not invoke onUnreadCountChange when opening the bell returns the same unread count', async () => {
        const onUnreadCountChange = vi.fn();
        render(<MemoryRouter><NotificationBell unreadCount={1} onUnreadCountChange={onUnreadCountChange} /></MemoryRouter>);

        await openBell();

        expect(onUnreadCountChange).not.toHaveBeenCalled();
    });

    it.each([
        ['en', 3, 'Notifications, 3 unread'],
        ['en', 14, 'Notifications, more than 9 unread'],
        ['cs', 14, 'Oznámení, více než 9 nepřečtených'],
    ] as const)('in %s names a %d unread bell with the count its badge shows (WCAG 2.5.3)', async (language, unread, name) => {
        await i18n.changeLanguage(language);
        render(<MemoryRouter><NotificationBell unreadCount={unread} onUnreadCountChange={() => undefined} /></MemoryRouter>);

        const bell = screen.getByTestId('notification-bell-button');
        expect(bell).toHaveAccessibleName(name);
        expectLabelInName(bell);
    });

    // Every CLDR plural category resolves to its own suffixed form, with no bare-key fallback:
    // cs one (1), few (2), other (5) and many (decimals, 1.5); en one (1) and other (1.5).
    it.each([
        ['cs', 1, 'Oznámení, 1 nepřečtené'],
        ['cs', 2, 'Oznámení, 2 nepřečtená'],
        ['cs', 5, 'Oznámení, 5 nepřečtených'],
        ['cs', 1.5, 'Oznámení, 1.5 nepřečteného'],
        ['en', 1, 'Notifications, 1 unread'],
        ['en', 1.5, 'Notifications, 1.5 unread'],
    ] as const)('in %s names a bell with %d unread in the matching plural form', async (language, unread, name) => {
        await i18n.changeLanguage(language);
        render(<MemoryRouter><NotificationBell unreadCount={unread} onUnreadCountChange={() => undefined} /></MemoryRouter>);

        expect(screen.getByTestId('notification-bell-button')).toHaveAccessibleName(name);
    });

    it.each([
        ['en', 14, '14 unread'],
        ['cs', 14, '14 nepřečtených'],
        ['cs', 22, '22 nepřečtených'],
    ] as const)('in %s describes a capped bell with the exact count of %d', async (language, unread, description) => {
        await i18n.changeLanguage(language);
        render(<MemoryRouter><NotificationBell unreadCount={unread} onUnreadCountChange={() => undefined} /></MemoryRouter>);

        const bell = screen.getByTestId('notification-bell-button');
        expect(bell).toHaveAccessibleDescription(description);
        expectLabelInName(bell);
    });

    it.each([0, 3, 9])('adds no description when the badge shows the exact count (%d)', async (unread) => {
        await i18n.changeLanguage('en');
        render(<MemoryRouter><NotificationBell unreadCount={unread} onUnreadCountChange={() => undefined} /></MemoryRouter>);

        const bell = screen.getByTestId('notification-bell-button');
        expect(bell).not.toHaveAttribute('aria-describedby');
        expect(bell).toHaveAccessibleDescription('');
    });

    it('closes on Escape and returns focus to the bell (AX-10)', async () => {
        render(<MemoryRouter><BellHarness /></MemoryRouter>);

        const user = await openBell();
        // Focus sits inside the panel when Escape is pressed.
        screen.getByRole('button', { name: 'Close' }).focus();
        await user.keyboard('{Escape}');

        expect(screen.queryByTestId('notification-dropdown-panel')).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: bellName() })).toHaveFocus();
    });

    it('shows a compact focus-stable retry instead of an empty dropdown when the initial list request fails', async () => {
        let listRequests = 0;
        let releaseRetry!: () => void;
        const retryGate = new Promise<void>((resolve) => { releaseRetry = resolve; });
        server.use(
            http.get('*/api/v1/notifications', async () => {
                listRequests += 1;
                if (listRequests === 1) {
                    return HttpResponse.json({ detail: 'failed' }, { status: 500 });
                }
                await retryGate;
                return HttpResponse.json({
                    items: [],
                    total: 0,
                    skip: 0,
                    limit: 10,
                    unread_count: 0,
                });
            }),
        );
        const user = userEvent.setup({ delay: null });
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        await user.click(screen.getByRole('button', { name: bellName() }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Could not load notifications. Try again.');
        expect(screen.queryByText('No notifications')).not.toBeInTheDocument();
        const retry = screen.getByRole('button', { name: 'Retry' });

        await user.click(retry);
        await waitFor(() => expect(listRequests).toBe(2));
        expect(retry).toHaveFocus();
        expect(retry).toHaveAttribute('aria-disabled', 'true');
        expect(retry).toHaveAttribute('aria-busy', 'true');
        fireEvent.click(retry);
        expect(listRequests).toBe(2);

        releaseRetry();
        expect(await screen.findByText('No notifications')).toBeInTheDocument();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('keeps safe rows visible and labels them stale when reopening refresh fails', async () => {
        let listRequests = 0;
        server.use(
            http.get('*/api/v1/notifications', () => {
                listRequests += 1;
                if (listRequests > 1) {
                    return HttpResponse.json({ detail: 'failed' }, { status: 500 });
                }
                return HttpResponse.json({
                    items: [linkedUnread],
                    total: 1,
                    skip: 0,
                    limit: 10,
                    unread_count: 1,
                });
            }),
        );
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        const user = await openBell();
        await user.click(screen.getByRole('button', { name: 'Close' }));
        await user.click(screen.getByRole('button', { name: bellName() }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Notifications may be out of date. Try again.');
        expect(screen.getByText(linkedUnread.title)).toBeInTheDocument();
        expect(screen.queryByText('No notifications')).not.toBeInTheDocument();
    });

    it('clears previously loaded dropdown rows when reopening refresh is denied', async () => {
        let listRequests = 0;
        server.use(
            http.get('*/api/v1/notifications', () => {
                listRequests += 1;
                if (listRequests > 1) {
                    return HttpResponse.json({ detail: 'forbidden' }, { status: 403 });
                }
                return HttpResponse.json({
                    items: [linkedUnread],
                    total: 1,
                    skip: 0,
                    limit: 10,
                    unread_count: 1,
                });
            }),
        );
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        const user = await openBell();
        expect(screen.getByTestId('notification-bell-button')).toHaveTextContent('1');
        expect(screen.getByTestId('notification-bell-button')).toHaveAccessibleName('Notifications, 1 unread');
        expect(screen.getByRole('status', { name: 'Unread count' })).toHaveTextContent('1');
        await user.click(screen.getByRole('button', { name: 'Close' }));
        await user.click(screen.getByRole('button', { name: bellName() }));

        expect(await screen.findByRole('alert')).toHaveTextContent('You do not have access to notifications.');
        expect(screen.queryByText(linkedUnread.title)).not.toBeInTheDocument();
        expect(screen.queryByText('No notifications')).not.toBeInTheDocument();
        expect(screen.getByTestId('notification-bell-button')).not.toHaveTextContent('1');
        expect(screen.getByRole('status', { name: 'Unread count' })).toHaveTextContent('0');
    });

    it('keeps a newer denied result when an older overlapping reopen request succeeds late', async () => {
        let listRequests = 0;
        let releaseOlderRequest!: () => void;
        const olderRequestGate = new Promise<void>((resolve) => { releaseOlderRequest = resolve; });
        server.use(
            http.get('*/api/v1/notifications', async () => {
                listRequests += 1;
                if (listRequests === 1) {
                    await olderRequestGate;
                    return HttpResponse.json({
                        items: [linkedUnread],
                        total: 1,
                        skip: 0,
                        limit: 10,
                        unread_count: 1,
                    });
                }
                return HttpResponse.json({ detail: 'forbidden' }, { status: 403 });
            }),
        );
        const user = userEvent.setup({ delay: null });
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        await user.click(screen.getByRole('button', { name: bellName() }));
        await waitFor(() => expect(listRequests).toBe(1));
        await user.click(screen.getByRole('button', { name: 'Close' }));
        await user.click(screen.getByRole('button', { name: bellName() }));

        expect(await screen.findByRole('alert')).toHaveTextContent('You do not have access to notifications.');
        await act(async () => {
            releaseOlderRequest();
            await olderRequestGate;
            await Promise.resolve();
        });

        expect(screen.getByRole('alert')).toHaveTextContent('You do not have access to notifications.');
        expect(screen.queryByText(linkedUnread.title)).not.toBeInTheDocument();
    });

    it('does not let an older pending mutation resurrect rows or count after a newer denial', async () => {
        let listRequests = 0;
        let mutationRequests = 0;
        let releaseMutation!: () => void;
        const mutationGate = new Promise<void>((resolve) => { releaseMutation = resolve; });
        server.use(
            http.get('*/api/v1/notifications', () => {
                listRequests += 1;
                return listRequests === 1
                    ? HttpResponse.json({
                        items: [linkedUnread],
                        total: 1,
                        skip: 0,
                        limit: 10,
                        unread_count: 1,
                    })
                    : HttpResponse.json({ detail: 'forbidden' }, { status: 403 });
            }),
            http.post('*/api/v1/notifications/202/read', async () => {
                mutationRequests += 1;
                await mutationGate;
                return HttpResponse.json({ unread_count: 4 });
            }),
        );
        const user = userEvent.setup({ delay: null });
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        await openBell();
        await user.click(screen.getByRole('button', { name: 'Mark as read' }));
        await waitFor(() => expect(mutationRequests).toBe(1));
        await user.click(screen.getByRole('button', { name: 'Close' }));
        await user.click(screen.getByRole('button', { name: bellName() }));
        expect(await screen.findByRole('alert')).toHaveTextContent('You do not have access to notifications.');

        await act(async () => {
            releaseMutation();
            await mutationGate;
            await Promise.resolve();
        });

        expect(screen.getByRole('alert')).toHaveTextContent('You do not have access to notifications.');
        expect(screen.queryByText(linkedUnread.title)).not.toBeInTheDocument();
        expect(screen.getByRole('status', { name: 'Unread count' })).toHaveTextContent('0');
    });

    it('keeps hover, focus, and resource navigation free of read-state mutations', async () => {
        render(
            <MemoryRouter initialEntries={['/']}>
                <Routes>
                    <Route path="*" element={<><BellHarness /><LocationDisplay /></>} />
                </Routes>
            </MemoryRouter>,
        );
        const user = await openBell();
        const resourceLink = screen.getByRole('link', { name: /Issue due soon/ });

        await user.hover(resourceLink);
        resourceLink.focus();
        expect(readRequests).toBe(0);
        expect(unreadRequests).toBe(0);

        await user.click(resourceLink);
        expect(screen.getByTestId('location')).toHaveTextContent('/issues/77');
        expect(readRequests).toBe(0);
        expect(unreadRequests).toBe(0);
    });

    it('renders non-navigable content statically and changes state only after the explicit action succeeds', async () => {
        const item = { ...linkedUnread, id: 203, resource_type: null, resource_id: null };
        installHandlers(item);
        render(<MemoryRouter><BellHarness item={item} /></MemoryRouter>);
        const user = await openBell();
        const title = screen.getByText(item.title);
        expect(title.closest('a,button')).toBeNull();

        const action = screen.getByRole('button', { name: 'Mark as read' });
        await user.click(action);

        await waitFor(() => expect(readRequests).toBe(1));
        expect(screen.getByRole('button', { name: 'Mark as unread' })).toBeEnabled();
        expect(screen.getByRole('status', { name: 'Unread count' })).toHaveTextContent('0');
    });

    it('allows only one pending request and supports the symmetric read-to-unread action', async () => {
        let releaseRead!: () => void;
        const readGate = new Promise<void>(resolve => { releaseRead = resolve; });
        server.use(
            http.post('*/api/v1/notifications/202/read', async () => {
                readRequests += 1;
                await readGate;
                return HttpResponse.json({ unread_count: 0 });
            }),
        );
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        const user = await openBell();
        const readAction = screen.getByRole('button', { name: 'Mark as read' });

        await user.click(readAction);
        await waitFor(() => expect(readRequests).toBe(1));
        expect(readAction).toBeEnabled();
        expect(readAction).toHaveAttribute('aria-disabled', 'true');
        expect(readAction).toHaveAttribute('aria-busy', 'true');
        expect(readAction).toHaveFocus();
        const markAll = screen.getByRole('button', { name: 'Mark all as read' });
        expect(markAll).toBeEnabled();
        expect(markAll).toHaveAttribute('aria-disabled', 'true');
        expect(markAll).toHaveAttribute('aria-busy', 'false');
        fireEvent.click(readAction);
        fireEvent.click(markAll);
        expect(readRequests).toBe(1);
        expect(markAllRequests).toBe(0);
        releaseRead();

        const unreadAction = await screen.findByRole('button', { name: 'Mark as unread' });
        await user.click(unreadAction);
        await waitFor(() => expect(unreadRequests).toBe(1));
        expect(screen.getByRole('button', { name: 'Mark as read' })).toBeEnabled();
        expect(screen.getByRole('status', { name: 'Unread count' })).toHaveTextContent('1');
    });

    it('preserves the item and count on failure and renders one adjacent local alert', async () => {
        server.use(
            http.post('*/api/v1/notifications/202/read', () => {
                readRequests += 1;
                return HttpResponse.json({ detail: 'failed' }, { status: 500 });
            }),
        );
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        const user = await openBell();
        const action = screen.getByRole('button', { name: 'Mark as read' });

        await user.click(action);

        const alert = await screen.findByRole('alert');
        expect(alert).toHaveTextContent('Could not update this notification. Try again.');
        expect(screen.getAllByRole('alert')).toHaveLength(1);
        expect(action).toHaveAttribute('aria-describedby', alert.id);
        expect(action).toHaveFocus();
        expect(screen.getByRole('button', { name: 'Mark as read' })).toBeEnabled();
        expect(screen.getByRole('status', { name: 'Unread count' })).toHaveTextContent('1');

        server.use(http.post('*/api/v1/notifications/read-all', () => HttpResponse.json({}, { status: 500 })));
        await user.click(screen.getByRole('button', { name: 'Mark all as read' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Could not mark all notifications as read. Try again.');
        expect(screen.getAllByRole('alert')).toHaveLength(1);
    });

    it('keeps mark-all state unchanged on failure and reports one adjacent alert', async () => {
        server.use(
            http.post('*/api/v1/notifications/read-all', () => {
                markAllRequests += 1;
                return HttpResponse.json({ detail: 'failed' }, { status: 500 });
            }),
        );
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        const user = await openBell();
        const markAll = screen.getByRole('button', { name: 'Mark all as read' });

        await user.click(markAll);

        const alert = await screen.findByRole('alert');
        expect(markAllRequests).toBe(1);
        expect(alert).toHaveTextContent('Could not mark all notifications as read. Try again.');
        expect(markAll).toHaveAttribute('aria-describedby', alert.id);
        expect(markAll).toHaveFocus();
        expect(screen.getByRole('button', { name: 'Mark as read' })).toBeEnabled();
        expect(screen.getByRole('status', { name: 'Unread count' })).toHaveTextContent('1');
    });

    it('clears a failed row-action alert only after a current successful reopen refresh commits', async () => {
        let listRequests = 0;
        let releaseRefresh!: () => void;
        const refreshGate = new Promise<void>((resolve) => { releaseRefresh = resolve; });
        server.use(
            http.get('*/api/v1/notifications', async () => {
                listRequests += 1;
                if (listRequests > 1) {
                    await refreshGate;
                }
                return HttpResponse.json({
                    items: [linkedUnread],
                    total: 1,
                    skip: 0,
                    limit: 10,
                    unread_count: 1,
                });
            }),
            http.post('*/api/v1/notifications/202/read', () => (
                HttpResponse.json({ detail: 'failed' }, { status: 500 })
            )),
        );
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        const user = await openBell();
        await user.click(screen.getByRole('button', { name: 'Mark as read' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Could not update this notification. Try again.');

        await user.click(screen.getByRole('button', { name: 'Close' }));
        await user.click(screen.getByRole('button', { name: bellName() }));
        await waitFor(() => expect(listRequests).toBe(2));
        expect(screen.getByRole('alert')).toHaveTextContent('Could not update this notification. Try again.');

        await act(async () => {
            releaseRefresh();
            await refreshGate;
            await Promise.resolve();
        });

        await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
        expect(screen.getByText(linkedUnread.title)).toBeInTheDocument();
    });

    it('clears a failed mark-all alert on denial and keeps it cleared after recovery', async () => {
        let listRequests = 0;
        server.use(
            http.get('*/api/v1/notifications', () => {
                listRequests += 1;
                if (listRequests === 2) {
                    return HttpResponse.json({ detail: 'forbidden' }, { status: 403 });
                }
                return HttpResponse.json({
                    items: [linkedUnread],
                    total: 1,
                    skip: 0,
                    limit: 10,
                    unread_count: 1,
                });
            }),
            http.post('*/api/v1/notifications/read-all', () => (
                HttpResponse.json({ detail: 'failed' }, { status: 500 })
            )),
        );
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        const user = await openBell();
        await user.click(screen.getByRole('button', { name: 'Mark all as read' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Could not mark all notifications as read. Try again.');

        await user.click(screen.getByRole('button', { name: 'Close' }));
        await user.click(screen.getByRole('button', { name: bellName() }));
        expect(await screen.findByText('You do not have access to notifications.')).toBeInTheDocument();
        expect(screen.getAllByRole('alert')).toHaveLength(1);
        expect(screen.queryByText('Could not mark all notifications as read. Try again.')).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Close' }));
        await user.click(screen.getByRole('button', { name: bellName() }));
        expect(await screen.findByText(linkedUnread.title)).toBeInTheDocument();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('applies mark-all item and count changes only after server acknowledgement', async () => {
        let releaseMarkAll!: () => void;
        const markAllGate = new Promise<void>(resolve => { releaseMarkAll = resolve; });
        server.use(
            http.post('*/api/v1/notifications/read-all', async () => {
                markAllRequests += 1;
                await markAllGate;
                return new HttpResponse(null, { status: 204 });
            }),
        );
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        const user = await openBell();
        const markAll = screen.getByRole('button', { name: 'Mark all as read' });

        await user.click(markAll);
        await waitFor(() => expect(markAllRequests).toBe(1));
        expect(markAll).toBeEnabled();
        expect(markAll).toHaveAttribute('aria-disabled', 'true');
        expect(markAll).toHaveAttribute('aria-busy', 'true');
        expect(markAll).toHaveFocus();
        const rowAction = screen.getByRole('button', { name: 'Mark as read' });
        expect(rowAction).toBeEnabled();
        expect(rowAction).toHaveAttribute('aria-disabled', 'true');
        fireEvent.click(markAll);
        fireEvent.click(rowAction);
        expect(markAllRequests).toBe(1);
        expect(readRequests).toBe(0);
        expect(screen.getByRole('status', { name: 'Unread count' })).toHaveTextContent('1');
        releaseMarkAll();

        expect(await screen.findByRole('button', { name: 'Mark as unread' })).toBeEnabled();
        expect(screen.getByRole('status', { name: 'Unread count' })).toHaveTextContent('0');
    });

    it('localizes read, unread, and mark-all actions and failures in Czech', async () => {
        await i18n.changeLanguage('cs');
        server.use(http.post('*/api/v1/notifications/202/read', () => HttpResponse.json({}, { status: 500 })));
        render(<MemoryRouter><BellHarness /></MemoryRouter>);
        const user = await openBell();

        await user.click(screen.getByRole('button', { name: 'Označit jako přečtené' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Oznámení se nepodařilo aktualizovat. Zkuste to znovu.');

        server.use(http.post('*/api/v1/notifications/202/read', () => HttpResponse.json({ unread_count: 0 })));
        await user.click(screen.getByRole('button', { name: 'Označit jako přečtené' }));
        const markUnread = await screen.findByRole('button', { name: 'Označit jako nepřečtené' });

        server.use(http.post('*/api/v1/notifications/202/unread', () => HttpResponse.json({}, { status: 500 })));
        await user.click(markUnread);
        expect(await screen.findByRole('alert')).toHaveTextContent('Oznámení se nepodařilo aktualizovat. Zkuste to znovu.');
        expect(screen.getAllByRole('alert')).toHaveLength(1);

        server.use(http.post('*/api/v1/notifications/202/unread', () => HttpResponse.json({ unread_count: 1 })));
        await user.click(screen.getByRole('button', { name: 'Označit jako nepřečtené' }));
        await screen.findByRole('button', { name: 'Označit jako přečtené' });

        server.use(http.post('*/api/v1/notifications/read-all', () => HttpResponse.json({}, { status: 500 })));
        await user.click(screen.getByRole('button', { name: 'Označit vše jako přečtené' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Oznámení se nepodařilo označit jako přečtená. Zkuste to znovu.');
        expect(screen.getAllByRole('alert')).toHaveLength(1);
    });
});
