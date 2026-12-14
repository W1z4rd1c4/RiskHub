/**
 * The `pending_change.*` strings every module namespace provides (en + cs); a locale test
 * keeps the four namespaces complete, since the module-bound `t` in PendingChangePanel is
 * not key-checked by the static usage validator. Kept out of the component module so that
 * module exports only components (React Fast Refresh).
 */
export const PENDING_CHANGE_PANEL_KEYS = [
    'title',
    'badge',
    'cancel',
    'requested_by_at',
    'unknown_requester',
    'diff_restricted',
] as const;
export type PendingChangePanelKey = typeof PENDING_CHANGE_PANEL_KEYS[number];
