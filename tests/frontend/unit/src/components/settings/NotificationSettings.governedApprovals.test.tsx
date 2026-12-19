import type * as HooksModule from '@/i18n/hooks';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/i18n/hooks', async (importOriginal) => ({
    ...(await importOriginal<typeof HooksModule>()),
    useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock('@/services/notificationsApi', () => ({
    notificationsApi: {
        getPreferences: vi.fn(),
        updatePreferences: vi.fn(),
    },
}));

vi.mock('@/services/logger', () => ({ logError: vi.fn() }));

import { NotificationSettings } from '@/components/settings/NotificationSettings';
import { FeedbackProvider } from '@/contexts/FeedbackContext';
import { notificationsApi } from '@/services/notificationsApi';
import type { NotificationPreferences } from '@/types/notification';

const preferences: NotificationPreferences = {
    approval_pending: true,
    approval_resolved: true,
    approval_cancelled: true,
    governed_approval_action_required: true,
    governed_approval_request_updates: true,
    kri_due_soon: true,
    kri_due_tomorrow: true,
    kri_overdue: true,
    kri_near_breach: true,
    kri_breach_detected: true,
    questionnaire_sent: true,
    questionnaire_due_soon: true,
    questionnaire_overdue: true,
    questionnaire_submitted: true,
    questionnaire_clarification_requested: true,
    issue_assigned: true,
    issue_due_soon: true,
    issue_overdue: true,
    issue_exception_requested: true,
    issue_exception_approved: true,
};

describe('NotificationSettings governed approval preferences', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(notificationsApi.getPreferences).mockResolvedValue(preferences);
        vi.mocked(notificationsApi.updatePreferences).mockImplementation((update) => Promise.resolve(({
            ...preferences,
            ...update,
        })));
    });

    it('renders two accessible default-on switches and persists them independently', async () => {
        render(<NotificationSettings />);

        const actionRequired = await screen.findByRole('switch', {
            name: 'notifications.governed_approval_action_required',
        });
        const requestUpdates = screen.getByRole('switch', {
            name: 'notifications.governed_approval_request_updates',
        });
        expect(actionRequired).toHaveAttribute('aria-checked', 'true');
        expect(requestUpdates).toHaveAttribute('aria-checked', 'true');

        fireEvent.click(actionRequired);
        await waitFor(() => {
            expect(notificationsApi.updatePreferences).toHaveBeenCalledWith({
                governed_approval_action_required: false,
            });
        });
    });
    it('rolls back and reports a failed save as an error toast (GAP-C-14)', async () => {
        vi.mocked(notificationsApi.updatePreferences).mockRejectedValueOnce(new Error('offline'));
        render(<FeedbackProvider><NotificationSettings /></FeedbackProvider>);

        const toggle = await screen.findByRole('switch', { name: 'notifications.governed_approval_action_required' });
        fireEvent.click(toggle);

        const toast = (await screen.findByText('notifications.save_failed')).closest('li');
        expect(toast).toHaveAttribute('data-tone', 'danger');
        await waitFor(() => expect(toggle).toHaveAttribute('aria-checked', 'true'));
    });
});
