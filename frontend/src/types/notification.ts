/**
 * Notification types for in-app notifications.
 */

export type NotificationType =
    | 'approval_pending'
    | 'approval_resolved'
    | 'approval_cancelled'
    | 'governed_approval_action_required'
    | 'governed_approval_request_updates'
    | 'kri_due_soon'
    | 'kri_due_tomorrow'
    | 'kri_overdue'
    | 'kri_near_breach'
    | 'kri_breach_detected'
    | 'questionnaire_sent'
    | 'questionnaire_due_soon'
    | 'questionnaire_overdue'
    | 'questionnaire_submitted'
    | 'questionnaire_clarification_requested'
    | 'issue_assigned'
    | 'issue_due_soon'
    | 'issue_overdue'
    | 'issue_exception_requested'
    | 'issue_exception_approved';

export interface Notification {
    id: number;
    type: NotificationType;
    title: string;
    message: string;
    resource_type?: string | null;
    resource_id?: number | null;
    is_read: boolean;
    created_at: string;
    expires_at?: string | null;
}

export interface NotificationListResponse {
    items: Notification[];
    total: number;
    skip: number;
    limit: number;
    unread_count: number;
}

export interface NotificationQueryParams {
    skip?: number;
    limit?: number;
    unread_only?: boolean;
}

export interface NotificationPreferences {
    approval_pending: boolean;
    approval_resolved: boolean;
    approval_cancelled: boolean;
    governed_approval_action_required: boolean;
    governed_approval_request_updates: boolean;
    kri_due_soon: boolean;
    kri_due_tomorrow: boolean;
    kri_overdue: boolean;
    kri_near_breach: boolean;
    kri_breach_detected: boolean;
    questionnaire_sent: boolean;
    questionnaire_due_soon: boolean;
    questionnaire_overdue: boolean;
    questionnaire_submitted: boolean;
    questionnaire_clarification_requested: boolean;
    issue_assigned: boolean;
    issue_due_soon: boolean;
    issue_overdue: boolean;
    issue_exception_requested: boolean;
    issue_exception_approved: boolean;
}

export type NotificationPreferencesUpdate = Partial<NotificationPreferences>;
