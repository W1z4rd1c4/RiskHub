import type { RecentLogEntry } from '@/services/adminApi';

const AUDIT_EXPORT_HEADERS = ['Timestamp', 'Level', 'Event', 'User ID', 'IP', 'Request ID', 'Details'];

function needsSpreadsheetNeutralization(value: string): boolean {
    const firstCharacter = value[0];

    if (firstCharacter === '\t' || firstCharacter === '\r' || firstCharacter === '\n') {
        return true;
    }

    let firstContentIndex = 0;
    while (
        value[firstContentIndex] === ' ' ||
        value[firstContentIndex] === '\t' ||
        value[firstContentIndex] === '\r' ||
        value[firstContentIndex] === '\n'
    ) {
        firstContentIndex += 1;
    }

    const firstContentCharacter = value[firstContentIndex];
    return (
        firstContentCharacter === '=' ||
        firstContentCharacter === '+' ||
        firstContentCharacter === '-' ||
        firstContentCharacter === '@'
    );
}

function quoteCsv(value: unknown): string {
    const originalValue = String(value ?? '');
    let spreadsheetSafeValue = originalValue;

    if (needsSpreadsheetNeutralization(originalValue)) {
        spreadsheetSafeValue = `'${originalValue}`;
    }

    return `"${spreadsheetSafeValue.replace(/"/g, '""')}"`;
}

function triggerDownload(blob: Blob, filename: string): void {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => {
        if (typeof URL.revokeObjectURL === 'function') {
            URL.revokeObjectURL(url);
        }
    }, 0);
}

export function buildAuditCsv(entries: RecentLogEntry[]): string {
    const rows = entries.map((entry) => [
        entry.timestamp,
        entry.level,
        entry.event,
        entry.user_id,
        entry.client_ip,
        entry.request_id,
        JSON.stringify(entry.extra),
    ]);

    return [AUDIT_EXPORT_HEADERS, ...rows].map((row) => row.map(quoteCsv).join(',')).join('\n');
}

export function buildAuditExportFilename(extension: string, now = new Date()): string {
    const safeTimestamp = now.toISOString().replace(/[:.]/g, '-');
    const normalizedExtension = extension.replace(/^\./, '');
    return `riskhub_audit_logs_${safeTimestamp}.${normalizedExtension}`;
}

export function exportAuditLogsToCsv(entries: RecentLogEntry[]): void {
    if (entries.length === 0) return;
    const blob = new Blob([buildAuditCsv(entries)], { type: 'text/csv;charset=utf-8;' });
    triggerDownload(blob, buildAuditExportFilename('csv'));
}

export function exportAuditLogsToJson(entries: RecentLogEntry[]): void {
    if (entries.length === 0) return;
    const blob = new Blob([JSON.stringify(entries, null, 2)], { type: 'application/json' });
    triggerDownload(blob, buildAuditExportFilename('json'));
}
