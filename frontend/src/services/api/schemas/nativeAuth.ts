import type { SafeParseResult, SchemaLike } from '@/services/api/apiTypes';
import type {
    LocalAuthChallenge, FactorSetupResponse, FactorEnrollmentResponse,
    ActionProofResponse, CompletedResponse, LocalAccountSecurityResponse,
} from '@/types/localAuth.generated';

type PlainRecord = Record<string, unknown>;

function ok<T>(data: T): SafeParseResult<T> {
    return { success: true, data };
}

function fail<T>(message: string): SafeParseResult<T> {
    return { success: false, error: { message } };
}

function createSchema<T>(validate: (input: unknown) => SafeParseResult<T>): SchemaLike<T> {
    return {
        safeParse: validate,
        parse(input: unknown): T {
            const result = validate(input);
            if (!result.success) throw new Error(result.error.message);
            return result.data;
        },
    };
}

function isPlainRecord(value: unknown): value is PlainRecord {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
    return typeof value === 'string' && value.length >= 1;
}

function isOptional300(value: unknown): value is 300 | undefined {
    return value === undefined || value === 300;
}

export const localAuthChallengeSchema: SchemaLike<LocalAuthChallenge> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('localAuthChallenge: expected object');
    if (input.status !== 'mfa_required' && input.status !== 'enrollment_required') {
        return fail('localAuthChallenge.status: invalid enum value');
    }
    if (!isNonEmptyString(input.challenge)) return fail('localAuthChallenge.challenge: expected non-empty string');
    if (!isOptional300(input.expires_in)) return fail('localAuthChallenge.expires_in: expected 300');
    const result: LocalAuthChallenge = { status: input.status, challenge: input.challenge };
    if (input.expires_in !== undefined) result.expires_in = input.expires_in;
    return ok(result);
});

export const accountSecuritySchema: SchemaLike<LocalAccountSecurityResponse> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('accountSecurity: expected object');
    if (typeof input.mfa_enabled !== 'boolean') return fail('accountSecurity.mfa_enabled: expected boolean');
    if (typeof input.factor_required !== 'boolean') return fail('accountSecurity.factor_required: expected boolean');
    if (input.mfa_policy !== 'required' && input.mfa_policy !== 'optional') {
        return fail('accountSecurity.mfa_policy: invalid enum value');
    }
    return ok({
        mfa_enabled: input.mfa_enabled,
        factor_required: input.factor_required,
        mfa_policy: input.mfa_policy,
    });
});

export const factorSetupSchema: SchemaLike<FactorSetupResponse> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('factorSetup: expected object');
    if (!isNonEmptyString(input.challenge)) return fail('factorSetup.challenge: expected non-empty string');
    if (typeof input.provisioning_uri !== 'string' || !input.provisioning_uri.startsWith('otpauth://totp/')) {
        return fail('factorSetup.provisioning_uri: expected otpauth://totp/ URI');
    }
    try {
        if (!/^[A-Z2-7]+$/.test(new URL(input.provisioning_uri).searchParams.get('secret') ?? '')) {
            return fail('factorSetup.provisioning_uri: invalid secret');
        }
    } catch {
        return fail('factorSetup.provisioning_uri: malformed URI');
    }
    if (!isOptional300(input.expires_in)) return fail('factorSetup.expires_in: expected 300');
    const result: FactorSetupResponse = {
        challenge: input.challenge,
        provisioning_uri: input.provisioning_uri,
    };
    if (input.expires_in !== undefined) result.expires_in = input.expires_in;
    return ok(result);
});

export const factorEnrollmentSchema: SchemaLike<FactorEnrollmentResponse> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('factorEnrollment: expected object');
    if (input.status !== undefined && input.status !== 'enrolled') {
        return fail('factorEnrollment.status: expected "enrolled"');
    }
    if (!Array.isArray(input.recovery_codes) || input.recovery_codes.length < 1 || !input.recovery_codes.every(isNonEmptyString)) {
        return fail('factorEnrollment.recovery_codes: expected non-empty string[]');
    }
    if (
        input.notification_status !== undefined
        && input.notification_status !== null
        && input.notification_status !== 'pending'
        && input.notification_status !== 'failed'
    ) {
        return fail('factorEnrollment.notification_status: invalid enum value');
    }
    const result: FactorEnrollmentResponse = { recovery_codes: input.recovery_codes };
    if (input.status !== undefined) result.status = input.status;
    if (input.notification_status !== undefined) result.notification_status = input.notification_status;
    return ok(result);
});

export const completedSchema: SchemaLike<CompletedResponse> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('completed: expected object');
    if (input.status !== undefined && input.status !== 'completed') {
        return fail('completed.status: expected "completed"');
    }
    if (input.reauthentication_required !== undefined && typeof input.reauthentication_required !== 'boolean') {
        return fail('completed.reauthentication_required: expected boolean');
    }
    const result: CompletedResponse = { status: 'completed' };
    if (input.reauthentication_required !== undefined) {
        result.reauthentication_required = input.reauthentication_required;
    }
    return ok(result);
});

export const actionProofSchema: SchemaLike<ActionProofResponse> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('actionProof: expected object');
    if (!isNonEmptyString(input.proof)) return fail('actionProof.proof: expected non-empty string');
    if (!isOptional300(input.expires_in)) return fail('actionProof.expires_in: expected 300');
    const result: ActionProofResponse = { proof: input.proof };
    if (input.expires_in !== undefined) result.expires_in = input.expires_in;
    return ok(result);
});

export const acceptedSchema: SchemaLike<{ status: 'accepted' }> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('accepted: expected object');
    if (input.status !== undefined && input.status !== 'accepted') {
        return fail('accepted.status: expected "accepted"');
    }
    return ok({ status: 'accepted' });
});

export const enrollmentSchema: SchemaLike<LocalAuthChallenge | CompletedResponse> = createSchema((input) => {
    const challenge = localAuthChallengeSchema.safeParse(input);
    if (challenge.success) return challenge;
    const completed = completedSchema.safeParse(input);
    if (completed.success) return completed;
    return fail(`enrollment: ${challenge.error.message}; ${completed.error.message}`);
});
