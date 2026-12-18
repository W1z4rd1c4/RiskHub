import type { z } from 'zod';
import { extractErrorCode, readResponseBody } from '@/services/api/responseParsing';
import { authApi, type LoginRequest } from '@/services/authApi';
import { AuthRequestError, fetchAuthResponse } from '@/services/authRequest';
import { tokenResponseSchema } from '@/services/api/schemas/auth';
import {
    acceptedSchema, accountSecuritySchema, actionProofSchema, completedSchema, enrollmentSchema,
    factorEnrollmentSchema, factorSetupSchema, localAuthChallengeSchema,
} from '@/services/api/schemas/nativeAuth';
import type {
    ChallengeRequest, EmailChangeCompleteRequest, EmailChangeRequest, EnrollmentStartRequest,
    FactorReplacementRequest, FactorVerifyRequest, PasswordChangeRequest, RecentAuthenticationRequest,
    RecoveryStartRequest, ResetCompleteRequest, ResetRequest,
} from '@/types/localAuth.generated';

export type NativeErrorKind = 'invalid' | 'limited' | 'unavailable' | 'uncertain' | 'forbidden' | 'conflict';
export class NativeAuthError extends Error {
    readonly kind: NativeErrorKind;
    constructor(kind: NativeErrorKind) {
        super(kind);
        this.kind = kind;
        this.name = 'NativeAuthError';
    }
}

// Do not retain server bodies, validation inputs or network exceptions in errors.
// Mutations never auto-retry lost responses or handler failures (a lost response
// can follow a commit); only an explicit pre-handler 403 csrf_validation_failed
// refreshes CSRF once and retries once.
function sanitizedError(error: unknown): NativeAuthError {
    if (error instanceof NativeAuthError) return error;
    if (error instanceof AuthRequestError && error.status) {
        if (error.status === 429) return new NativeAuthError('limited');
        if (error.status >= 500) return new NativeAuthError('unavailable');
        if (error.status === 409) return new NativeAuthError('conflict');
        if (error.status === 403) return new NativeAuthError('forbidden');
        return new NativeAuthError('invalid');
    }
    return new NativeAuthError('uncertain');
}

async function isCsrfValidationFailure(response: Response): Promise<boolean> {
    if (response.status !== 403) return false;
    const body = await readResponseBody(response);
    return body.isJson && extractErrorCode(body.json) === 'csrf_validation_failed';
}

interface RequestOptions { token?: string; signal?: AbortSignal }
export async function nativeIdentityPost<S extends z.ZodType>(
    path: string, body: unknown, schema: S, options: RequestOptions = {}, expectedStatus = 200, method: 'POST' | 'PATCH' = 'POST',
): Promise<z.output<S>> {
    try {
        const perform = async (allowCsrfRetry: boolean): Promise<z.output<S>> => {
            const csrfToken = allowCsrfRetry
                ? await authApi.ensureCsrf(options.signal)
                : await authApi.ensureCsrf(true, options.signal);
            if (options.signal?.aborted) throw new NativeAuthError('uncertain');
            const headers = new Headers({ 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken });
            if (options.token) headers.set('Authorization', `Bearer ${options.token}`);
            const response = await fetchAuthResponse(`/api/v1${path}`, {
                method, headers, body: JSON.stringify(body), credentials: 'include',
                cache: 'no-store', signal: options.signal,
            });
            if (!response.ok) {
                if (allowCsrfRetry && !options.signal?.aborted && await isCsrfValidationFailure(response)) {
                    return perform(false);
                }
                throw new AuthRequestError({ code: 'AUTH_REQUEST_FAILED', message: 'Native request failed', status: response.status });
            }
            if (response.status !== expectedStatus) throw new NativeAuthError('uncertain');
            const parsed = schema.safeParse(await response.json());
            if (!parsed.success) throw new NativeAuthError('uncertain');
            return parsed.data;
        };
        return await perform(true);
    } catch (error) {
        throw sanitizedError(error);
    }
}

export async function nativeIdentityGet<S extends z.ZodType>(path: string, schema: S, options: RequestOptions): Promise<z.output<S>> {
    try {
        const headers = new Headers();
        if (options.token) headers.set('Authorization', `Bearer ${options.token}`);
        const response = await fetchAuthResponse(`/api/v1${path}`, {
            headers, credentials: 'include', cache: 'no-store', signal: options.signal,
        });
        if (!response.ok) throw new AuthRequestError({ code: 'AUTH_REQUEST_FAILED', message: 'Identity unavailable', status: response.status });
        if (response.status !== 200) throw new NativeAuthError('uncertain');
        return schema.parse(await response.json());
    } catch (error) { throw sanitizedError(error); }
}

// Local credential callers retain their domain prefix; admin identity mutations
// share the same no-retry, status-checked and sanitized transport.
const post = <S extends z.ZodType>(path: string, body: unknown, schema: S, options?: RequestOptions, status = 200) =>
    nativeIdentityPost(`/auth/local${path}`, body, schema, options, status);

export const nativeAuthApi = {
    account: (token: string, signal?: AbortSignal) => nativeIdentityGet('/auth/local/account', accountSecuritySchema, { token, signal }),
    async login(body: LoginRequest, signal?: AbortSignal) {
        try { return await authApi.login(body, signal); } catch (error) { throw sanitizedError(error); }
    },
    verify: (body: FactorVerifyRequest, options?: RequestOptions) => post('/mfa/verify', body, tokenResponseSchema, options),
    enrollment: (body: EnrollmentStartRequest, options?: RequestOptions) => post('/enrollment/start', body, enrollmentSchema, options, 202),
    setup: (body: ChallengeRequest, options?: RequestOptions) => post('/mfa/setup', body, factorSetupSchema, options),
    confirmEnrollment: (body: FactorVerifyRequest, options?: RequestOptions) => post('/mfa/confirm', body, factorEnrollmentSchema, options),
    resetRequest: (body: ResetRequest, options?: RequestOptions) => post('/password/reset/request', body, acceptedSchema, options, 202),
    resetComplete: (body: ResetCompleteRequest, options?: RequestOptions) => post('/password/reset/complete', body, completedSchema, options),
    recentAuth: (body: RecentAuthenticationRequest, options?: RequestOptions) => post('/recent-auth', body, actionProofSchema, options),
    changePassword: (body: PasswordChangeRequest, options?: RequestOptions) => post('/password/change', body, completedSchema, options),
    changeEmail: (body: EmailChangeRequest, options?: RequestOptions) => post('/email/change', body, acceptedSchema, options, 202),
    confirmEmail: (body: EmailChangeCompleteRequest, options?: RequestOptions) => post('/email/confirm', body, completedSchema, options),
    enrollFactor: (body: FactorReplacementRequest, options?: RequestOptions) => post('/mfa/enroll', body, localAuthChallengeSchema, options, 202),
    replaceFactor: (body: FactorReplacementRequest, options?: RequestOptions) => post('/factor/replace', body, factorSetupSchema, options),
    confirmReplacement: (body: FactorVerifyRequest, options?: RequestOptions) => post('/factor/confirm', body, factorEnrollmentSchema, options),
    regenerateCodes: (body: FactorReplacementRequest, options?: RequestOptions) => post('/recovery-codes/regenerate', body, factorEnrollmentSchema, options),
    recoveryStart: (body: RecoveryStartRequest, options?: RequestOptions) => post('/recovery/start', body, factorSetupSchema, options),
    recoveryConfirm: (body: FactorVerifyRequest, options?: RequestOptions) => post('/recovery/confirm', body, factorEnrollmentSchema, options),
};
