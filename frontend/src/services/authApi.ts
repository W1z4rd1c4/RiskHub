/**
 * Authentication API client for JWT-based authentication
 */

import type { infer as ZodInfer, ZodTypeAny } from 'zod';
import type { LocalAuthChallenge } from '@/types/localAuth.generated';
import { localAuthChallengeSchema } from '@/services/api/schemas/nativeAuth';

import { ApiClientError } from '@/services/api/apiErrors';
import {
    authConfigResponseSchema,
    authUserSchema,
    logoutSuccessSchema,
    meCapabilitiesSchema,
    ssoStartResponseSchema,
    tokenResponseSchema,
} from '@/services/api/schemas/auth';
import { voidSchema } from '@/services/api/schemas/common';
import {
    extractErrorCode,
    parseBodyWithSchema,
    rawErrorMessageFromBody,
    readResponseBody,
} from '@/services/api/responseParsing';
import { AuthRequestError, fetchAuthResponse } from '@/services/authRequest';
import { clearRefreshSessionHint } from '@/services/session/sessionStorage';
import { applyAnonymousSession } from '@/services/session/coordinator';
import { getSessionSnapshot } from '@/services/session/store';

const API_URL = '/api/v1/auth';

export type AuthMode = 'password' | 'microsoft_sso' | 'hybrid_dev';

export interface LoginRequest {
    email: string;
    password: string;
}

export interface DemoLoginRequest {
    email: string;
}

export interface DemoPersona {
    section: 'privileged' | 'department_heads' | 'employees';
    name: string;
    email: string;
    role_key: string;
    dept_key?: string | null;
    color: 'rose' | 'purple' | 'violet' | 'amber' | 'emerald' | 'sky' | 'teal' | 'indigo' | 'pink';
}

export interface IdentityConfig {
    mode: 'native' | 'entra' | 'development';
    external_directory: 'enabled' | 'disabled';
    local_enrollment_enabled: boolean;
    password_reset_enabled: boolean;
    factor_management_enabled: boolean;
    recovery_method: 'governed_local' | 'identity_provider' | 'unsupported';
}

export interface CurrentIdentityCapabilities {
    can_invite_users: boolean;
    can_manage_own_credentials: boolean;
    can_import_directory_users: boolean;
    can_check_directory_users: boolean;
}

export interface AuthConfigResponse {
    identity?: IdentityConfig | null;
    auth_mode: AuthMode;
    demo_login_enabled: boolean;
    password_login_enabled: boolean;
    local_mfa_policy?: 'required' | 'optional' | null;
    strict_capabilities: boolean;
    sso: {
        enabled: boolean;
        provider: 'entra';
        tenant_id?: string | null;
        client_id?: string | null;
        authority?: string | null;
        scopes: string[];
    };
    sso_error?: string | null;
    demo_personas?: DemoPersona[];
}

export interface TokenResponse {
    access_token: string;
    token_type: string;
    post_login_redirect_to?: string | null;
    user: {
        id: number;
        email: string;
        name: string;
        role: string;
        role_display_name: string;
        entra_business_role?: string | null;
        department_id?: number | null;
        department_name?: string | null;
        permissions: string[];
        effective_permissions: string[];
        access_scope: 'global' | 'department' | 'manager';
        scope_label: string;
        me_capabilities?: MeCapabilities | null;
    };
}

export type AuthUser = TokenResponse['user'];

export interface MeCapabilities {
    identity?: CurrentIdentityCapabilities;
    can_view_user_directory: boolean;
    can_view_access_users: boolean;
    can_view_department_access_users: boolean;
    can_view_users_route: boolean;
    can_view_approvals: boolean;
    can_manage_access: boolean;
    can_view_department_access: boolean;
    can_view_admin_console: boolean;
    can_view_riskhub: boolean;
    can_view_governance: boolean;
    can_view_activity_log: boolean;
    can_view_committee: boolean;
    can_view_users_page: boolean;
    is_second_line: boolean;
    can_read_risks: boolean;
    can_read_controls: boolean;
    can_read_vendors: boolean;
    can_read_departments: boolean;
    resource_permissions: Record<string, boolean>;
}

interface ParsedAuthError {
    detail: string;
    code?: string;
}

async function parseAuthError(response: Response, fallbackMessage: string): Promise<ParsedAuthError> {
    const body = await readResponseBody(response);
    const detail = rawErrorMessageFromBody(body, response.status) || fallbackMessage;
    const code = body.isJson ? extractErrorCode(body.json) : undefined;
    return { detail, code };
}

function buildAuthRequestError(response: Response, detail: string): AuthRequestError {
    return new AuthRequestError({
        code: response.status >= 500 ? 'AUTH_SERVICE_UNAVAILABLE' : 'AUTH_REQUEST_FAILED',
        message: detail,
        rawMessage: detail,
        status: response.status,
    });
}

async function parseValidatedAuthBody<S extends ZodTypeAny>(
    response: Response,
    schema: S,
    fallbackMessage: string,
): Promise<ZodInfer<S>> {
    const body = await readResponseBody(response);
    try {
        return parseBodyWithSchema(body, schema, response.status);
    } catch (error) {
        if (error instanceof ApiClientError) {
            throw buildAuthRequestError(response, error.rawMessage ?? fallbackMessage);
        }
        throw buildAuthRequestError(response, fallbackMessage);
    }
}

async function requestAuthJson<S extends ZodTypeAny>(
    path: string,
    init: RequestInit,
    fallbackMessage: string,
    schema: S,
): Promise<ZodInfer<S>> {
    const response = await fetchAuthResponse(`${API_URL}${path}`, init);
    if (!response.ok) {
        const { detail } = await parseAuthError(response, fallbackMessage);
        throw buildAuthRequestError(response, detail);
    }
    return parseValidatedAuthBody(response, schema, fallbackMessage);
}

async function getAuthConfig(): Promise<AuthConfigResponse> {
    const response = await fetchAuthResponse(`${API_URL}/config`, {
        method: 'GET',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
    });

    if (!response.ok) {
        const { detail } = await parseAuthError(response, 'Failed to get auth config');
        throw new AuthRequestError({
            code: response.status >= 500 ? 'AUTH_SERVICE_UNAVAILABLE' : 'AUTH_CONFIG_LOAD_FAILED',
            message: detail,
            rawMessage: detail,
            status: response.status,
        });
    }

    return parseValidatedAuthBody(response, authConfigResponseSchema, 'Failed to get auth config');
}

async function fetchCsrfProtectedAuthResponse(
    path: string,
    buildInit: (csrfToken: string) => RequestInit,
    fallbackMessage: string,
    signal?: AbortSignal,
): Promise<Response> {
    const send = async (allowCsrfRetry: boolean): Promise<Response> => {
        const csrfToken = allowCsrfRetry
            ? await ensureCsrf(signal)
            : await ensureCsrf(true, signal);
        const response = await fetchAuthResponse(`${API_URL}${path}`, buildInit(csrfToken));
        if (!response.ok) {
            const parsedError = await parseAuthError(response, fallbackMessage);
            if (
                allowCsrfRetry
                && response.status === 403
                && parsedError.code === 'csrf_validation_failed'
                && !signal?.aborted
            ) {
                return send(false);
            }
            throw buildAuthRequestError(response, parsedError.detail);
        }
        return response;
    };

    return send(true);
}

async function login(credentials: LoginRequest, signal?: AbortSignal): Promise<TokenResponse | LocalAuthChallenge> {
    const response = await fetchCsrfProtectedAuthResponse('/login', (csrfToken) => ({
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
        body: JSON.stringify(credentials),
        credentials: 'include',
        signal,
    }), 'Login failed', signal);
    if (response.status === 202) {
        return parseValidatedAuthBody(response, localAuthChallengeSchema, 'Invalid authentication challenge');
    }
    if (response.status !== 200) throw buildAuthRequestError(response, 'Unexpected authentication response');
    return parseValidatedAuthBody(response, tokenResponseSchema, 'Invalid authentication session');
}

async function demoLogin(email: string): Promise<TokenResponse> {
    return requestAuthJson('/demo-login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email } satisfies DemoLoginRequest),
        credentials: 'include',
    }, 'Demo login failed', tokenResponseSchema);
}

async function ssoStart(returnTo?: string): Promise<{ nonce: string; state: string; expires_in: number }> {
    return requestAuthJson('/sso/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ return_to: returnTo ?? '/' }),
        credentials: 'include',
    }, 'SSO start failed', ssoStartResponseSchema);
}

async function ssoExchange(idToken: string, state: string): Promise<TokenResponse> {
    return requestAuthJson('/sso/exchange', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id_token: idToken, state }),
        credentials: 'include',
    }, 'SSO exchange failed', tokenResponseSchema);
}

async function getCurrentUser(token: string): Promise<TokenResponse['user']> {
    return requestAuthJson('/me', {
        headers: { 'Authorization': `Bearer ${token}` },
        credentials: 'include',
    }, 'Failed to get current user', authUserSchema);
}

async function getMeCapabilities(token: string): Promise<MeCapabilities> {
    return requestAuthJson('/me/capabilities', {
        headers: { 'Authorization': `Bearer ${token}` },
        credentials: 'include',
    }, 'Failed to get current user capabilities', meCapabilitiesSchema);
}

let csrfInFlight: {
    promise: Promise<string>;
    forced: boolean;
} | null = null;

function awaitWithAbortSignal<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
    if (!signal) {
        return promise;
    }
    if (signal.aborted) {
        return Promise.reject(new DOMException('The operation was aborted.', 'AbortError'));
    }
    let onAbort: (() => void) | null = null;
    const abortPromise = new Promise<never>((_resolve, reject) => {
        onAbort = () => {
            reject(new DOMException('The operation was aborted.', 'AbortError'));
        };
        signal.addEventListener('abort', onAbort, { once: true });
    });
    return Promise.race([promise, abortPromise]).finally(() => {
        if (onAbort) {
            signal.removeEventListener('abort', onAbort);
        }
    });
}

async function fetchCsrfToken(): Promise<string> {
    const message = 'Failed to initialize CSRF protection';
    const response = await fetchAuthResponse(`${API_URL}/csrf`, {
        method: 'GET',
        credentials: 'include',
        cache: 'no-store',
        redirect: 'error',
    });
    if (!response.ok) {
        const { detail } = await parseAuthError(response, message);
        throw buildAuthRequestError(response, detail);
    }
    await parseValidatedAuthBody(response, voidSchema, message);
    const token = response.headers.get('X-CSRF-Token');
    if (response.status !== 204 || !token || !/^[A-Za-z0-9_-]+$/.test(token)) {
        throw new AuthRequestError({ code: 'AUTH_REQUEST_FAILED', message, status: 403 });
    }
    return token;
}

// Keep each proof local to its operation while serializing overlapping seed fetches
// via csrfInFlight so concurrent callers never clobber each other's HttpOnly cookie.
function ensureCsrf(signal?: AbortSignal): Promise<string>;
function ensureCsrf(forceRefresh: boolean, signal?: AbortSignal): Promise<string>;
async function ensureCsrf(
    forceRefreshOrSignal?: boolean | AbortSignal,
    maybeSignal?: AbortSignal,
): Promise<string> {
    const forceRefresh = typeof forceRefreshOrSignal === 'boolean' ? forceRefreshOrSignal : false;
    const signal = typeof forceRefreshOrSignal === 'boolean' ? maybeSignal : forceRefreshOrSignal;

    if (signal?.aborted) {
        throw new DOMException('The operation was aborted.', 'AbortError');
    }

    if (csrfInFlight) {
        if (!forceRefresh || csrfInFlight.forced) {
            return awaitWithAbortSignal(csrfInFlight.promise, signal);
        }
        try {
            await awaitWithAbortSignal(csrfInFlight.promise, signal);
        } catch (error) {
            if (signal?.aborted) {
                throw error;
            }
            // Wait for the prior non-forced flight to settle before issuing a serialized fresh seed.
        }
        return ensureCsrf(true, signal);
    }

    const flightPromise = fetchCsrfToken().finally(() => {
        if (csrfInFlight?.promise === flightPromise) {
            csrfInFlight = null;
        }
    });
    csrfInFlight = { promise: flightPromise, forced: forceRefresh };
    return awaitWithAbortSignal(flightPromise, signal);
}

async function refresh(): Promise<TokenResponse> {
    const response = await fetchCsrfProtectedAuthResponse('/refresh', (csrfToken) => ({
        method: 'POST',
        headers: { 'X-CSRF-Token': csrfToken },
        credentials: 'include',
    }), 'Refresh failed');
    return parseValidatedAuthBody(response, tokenResponseSchema, 'Refresh failed');
}

async function logoutAll(): Promise<void> {
    const accessToken = getSessionSnapshot().token;
    await requestAuthJson('/logout-all', {
        method: 'POST',
        headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : undefined,
        credentials: 'include',
    }, 'Logout all failed', logoutSuccessSchema);
    applyAnonymousSession();
    clearRefreshSessionHint();
}

async function logout(): Promise<void> {
    const accessToken = getSessionSnapshot().token;
    const response = await fetchCsrfProtectedAuthResponse('/logout', (csrfToken) => {
        const headers = new Headers();
        if (accessToken) {
            headers.set('Authorization', `Bearer ${accessToken}`);
        }
        headers.set('X-CSRF-Token', csrfToken);
        return {
            method: 'POST',
            headers,
            credentials: 'include',
        };
    }, 'Logout failed');
    await parseValidatedAuthBody(response, logoutSuccessSchema, 'Logout failed');
}

export const authApi = {
    getAuthConfig,
    login,
    demoLogin,
    ssoStart,
    ssoExchange,
    getCurrentUser,
    getMeCapabilities,
    refresh,
    ensureCsrf,
    logoutAll,
    logout,
};
