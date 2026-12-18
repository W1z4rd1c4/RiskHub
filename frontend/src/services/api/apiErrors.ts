import { getErrorMessageKey } from '@/i18n/errorMessageKey';
import { AuthRequestError } from '@/services/authRequest';
import type { UiErrorCode } from '@/types/i18n';

import { RequestRuntimeError } from './requestRuntime';
import type { ApiClientErrorPayload } from './apiTypes';

export class ApiClientError extends Error {
    status?: number;
    code?: string;
    messageKey: string;
    rawMessage?: string;

    constructor(payload: ApiClientErrorPayload) {
        super(payload.messageKey);
        this.name = 'ApiClientError';
        this.status = payload.status;
        this.code = payload.code;
        this.messageKey = payload.messageKey;
        this.rawMessage = payload.rawMessage;
    }
}

export function parseErrorMessage(errorData: unknown, status: number): string {
    if (!errorData || typeof errorData !== 'object') {
        return `Request failed with status ${status}`;
    }

    const detail = (errorData as { detail?: unknown }).detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
        return detail
            .map((entry) => {
                if (typeof entry === 'string') return entry;
                if (entry && typeof entry === 'object') {
                    const row = entry as { msg?: string; message?: string };
                    return row.msg || row.message || JSON.stringify(entry);
                }
                return String(entry);
            })
            .join('; ');
    }
    if (detail && typeof detail === 'object') {
        const message = (detail as { message?: unknown }).message;
        if (typeof message === 'string') return message;
    }
    if (detail) return JSON.stringify(detail);

    return `Request failed with status ${status}`;
}

function getErrorCodeFromStatus(status?: number): UiErrorCode {
    if (status === 401) return 'UNAUTHORIZED';
    if (status === 403) return 'FORBIDDEN';
    if (status === 404) return 'NOT_FOUND';
    if (status === 422) return 'VALIDATION_ERROR';
    if (status !== undefined && status >= 500) return 'SERVER_ERROR';
    if (status !== undefined && status >= 400) return 'REQUEST_FAILED';
    return 'UNKNOWN_ERROR';
}

export function toApiClientError(error: unknown): ApiClientError {
    if (error instanceof ApiClientError) {
        return error;
    }

    if (error instanceof AuthRequestError) {
        const code: UiErrorCode = error.code === 'AUTH_REQUEST_TIMEOUT'
            ? 'REQUEST_TIMEOUT'
            : error.code === 'AUTH_SERVICE_UNAVAILABLE'
                ? 'SERVER_ERROR'
                : getErrorCodeFromStatus(error.status);
        return new ApiClientError({
            status: error.status,
            code,
            messageKey: getErrorMessageKey(code, error.status),
            rawMessage: error.rawMessage ?? error.message,
        });
    }

    if (error instanceof RequestRuntimeError) {
        return new ApiClientError({
            code: error.code === 'REQUEST_TIMEOUT' ? 'REQUEST_TIMEOUT' : 'NETWORK_ERROR',
            messageKey: getErrorMessageKey(error.code === 'REQUEST_TIMEOUT' ? 'REQUEST_TIMEOUT' : 'NETWORK_ERROR'),
            rawMessage: error.rawMessage ?? error.message,
        });
    }

    return new ApiClientError({
        code: 'NETWORK_ERROR',
        messageKey: getErrorMessageKey('NETWORK_ERROR'),
        rawMessage: error instanceof Error ? error.message : String(error),
    });
}
