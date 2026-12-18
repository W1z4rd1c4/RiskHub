import type {
    AuthConfigResponse,
    AuthMode,
    AuthUser,
    CurrentIdentityCapabilities,
    DemoPersona,
    IdentityConfig,
    MeCapabilities,
    TokenResponse,
} from '@/services/authApi';
import type { SafeParseResult, SchemaLike } from '@/services/api/apiTypes';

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

function isFiniteNumber(value: unknown): value is number {
    return typeof value === 'number' && Number.isFinite(value);
}

function isStringArray(value: unknown): value is string[] {
    return Array.isArray(value) && value.every((entry) => typeof entry === 'string');
}

function isNullableOptionalString(value: unknown): value is string | null | undefined {
    return value === undefined || value === null || typeof value === 'string';
}

function isNullableOptionalNumber(value: unknown): value is number | null | undefined {
    return value === undefined || value === null || isFiniteNumber(value);
}

function isOneOf<const T extends readonly string[]>(values: T, value: unknown): value is T[number] {
    return typeof value === 'string' && (values as readonly string[]).includes(value);
}

const DEMO_SECTIONS = ['privileged', 'department_heads', 'employees'] as const;
const DEMO_COLORS = ['rose', 'purple', 'violet', 'amber', 'emerald', 'sky', 'teal', 'indigo', 'pink'] as const;
const ACCESS_SCOPES = ['global', 'department', 'manager'] as const;
const IDENTITY_MODES = ['native', 'entra', 'development'] as const;
const EXTERNAL_DIRECTORY_STATES = ['enabled', 'disabled'] as const;
const RECOVERY_METHODS = ['governed_local', 'identity_provider', 'unsupported'] as const;
const AUTH_MODES = ['password', 'microsoft_sso', 'hybrid_dev'] as const satisfies readonly AuthMode[];
const LOCAL_MFA_POLICIES = ['required', 'optional'] as const;

interface FieldValidator {
    (value: unknown, fieldPath: string): SafeParseResult<unknown>;
    optional?: () => FieldValidator;
}

function makeFieldValidator(
    check: (value: unknown, fieldPath: string) => SafeParseResult<unknown>,
): FieldValidator {
    const validator: FieldValidator = (value, fieldPath) => check(value, fieldPath);
    validator.optional = () => makeFieldValidator((value, fieldPath) => (
        value === undefined ? ok(undefined) : check(value, fieldPath)
    ));
    return validator;
}

const z = {
    boolean: (): FieldValidator => makeFieldValidator((value, fieldPath) => (
        typeof value === 'boolean' ? ok(value) : fail(`${fieldPath}: expected boolean`)
    )),
    string: (): FieldValidator => makeFieldValidator((value, fieldPath) => (
        typeof value === 'string' ? ok(value) : fail(`${fieldPath}: expected string`)
    )),
    record: (_key: FieldValidator, valueValidator: FieldValidator): FieldValidator => makeFieldValidator((value, fieldPath) => {
        if (!isPlainRecord(value)) return fail(`${fieldPath}: expected record`);
        for (const [entryKey, entryVal] of Object.entries(value)) {
            const parsed = valueValidator(entryVal, `${fieldPath}.${entryKey}`);
            if (!parsed.success) return parsed;
        }
        return ok(value);
    }),
};

function passthroughObject<T>(shape: Record<string, FieldValidator>): SchemaLike<T> {
    const entries = Object.entries(shape);
    return createSchema<T>((input) => {
        if (!isPlainRecord(input)) return fail('expected object');
        const out: PlainRecord = { ...input };
        for (const [key, validator] of entries) {
            const parsed = validator(input[key], key);
            if (!parsed.success) return fail(parsed.error.message);
            if (parsed.data !== undefined) {
                out[key] = parsed.data;
            }
        }
        return ok(out as unknown as T);
    });
}

function schemaAsField<T>(schema: SchemaLike<T>): FieldValidator {
    return makeFieldValidator((value, fieldPath) => {
        const parsed = schema.safeParse(value);
        return parsed.success ? ok(parsed.data) : fail(`${fieldPath}: ${parsed.error.message}`);
    });
}

function validateDemoPersona(input: unknown): SafeParseResult<DemoPersona> {
    if (!isPlainRecord(input)) return fail('demoPersona: expected object');
    if (!isOneOf(DEMO_SECTIONS, input.section)) return fail('demoPersona.section: invalid enum value');
    if (typeof input.name !== 'string') return fail('demoPersona.name: expected string');
    if (typeof input.email !== 'string') return fail('demoPersona.email: expected string');
    if (typeof input.role_key !== 'string') return fail('demoPersona.role_key: expected string');
    if (!isNullableOptionalString(input.dept_key)) return fail('demoPersona.dept_key: expected string | null | undefined');
    if (!isOneOf(DEMO_COLORS, input.color)) return fail('demoPersona.color: invalid enum value');
    return ok(input as unknown as DemoPersona);
}

export const currentIdentityCapabilitiesSchema: SchemaLike<CurrentIdentityCapabilities> = passthroughObject({
    can_invite_users: z.boolean(),
    can_manage_own_credentials: z.boolean(),
    can_import_directory_users: z.boolean(),
    can_check_directory_users: z.boolean(),
});

export const meCapabilitiesSchema: SchemaLike<MeCapabilities> = passthroughObject({
    identity: schemaAsField(currentIdentityCapabilitiesSchema).optional!(),
    can_view_user_directory: z.boolean(),
    can_view_access_users: z.boolean(),
    can_view_department_access_users: z.boolean(),
    can_view_users_route: z.boolean(),
    can_view_approvals: z.boolean(),
    can_manage_access: z.boolean(),
    can_view_department_access: z.boolean(),
    can_view_admin_console: z.boolean(),
    can_view_riskhub: z.boolean(),
    can_view_governance: z.boolean(),
    can_view_activity_log: z.boolean(),
    can_view_committee: z.boolean(),
    can_view_users_page: z.boolean(),
    is_second_line: z.boolean(),
    can_read_risks: z.boolean(),
    can_read_controls: z.boolean(),
    can_read_vendors: z.boolean(),
    can_read_departments: z.boolean(),
    resource_permissions: z.record(z.string(), z.boolean()),
});

function validateAuthUser(input: unknown): SafeParseResult<AuthUser> {
    if (!isPlainRecord(input)) return fail('authUser: expected object');
    if (!isFiniteNumber(input.id)) return fail('authUser.id: expected number');
    if (typeof input.email !== 'string') return fail('authUser.email: expected string');
    if (typeof input.name !== 'string') return fail('authUser.name: expected string');
    if (typeof input.role !== 'string') return fail('authUser.role: expected string');
    if (typeof input.role_display_name !== 'string') return fail('authUser.role_display_name: expected string');
    if (!isNullableOptionalString(input.entra_business_role)) return fail('authUser.entra_business_role: expected string | null | undefined');
    if (!isNullableOptionalNumber(input.department_id)) return fail('authUser.department_id: expected number | null | undefined');
    if (!isNullableOptionalString(input.department_name)) return fail('authUser.department_name: expected string | null | undefined');
    if (!isStringArray(input.permissions)) return fail('authUser.permissions: expected string[]');
    if (!isStringArray(input.effective_permissions)) return fail('authUser.effective_permissions: expected string[]');
    if (!isOneOf(ACCESS_SCOPES, input.access_scope)) return fail('authUser.access_scope: invalid enum value');
    if (typeof input.scope_label !== 'string') return fail('authUser.scope_label: expected string');
    if (input.me_capabilities !== undefined && input.me_capabilities !== null) {
        const parsedCapabilities = meCapabilitiesSchema.safeParse(input.me_capabilities);
        if (!parsedCapabilities.success) return fail(parsedCapabilities.error.message);
        return ok({ ...input, me_capabilities: parsedCapabilities.data } as unknown as AuthUser);
    }
    return ok(input as unknown as AuthUser);
}

function validateIdentityConfig(input: unknown): SafeParseResult<IdentityConfig> {
    if (!isPlainRecord(input)) return fail('authConfig.identity: expected object');
    if (!isOneOf(IDENTITY_MODES, input.mode)) return fail('authConfig.identity.mode: invalid enum value');
    if (!isOneOf(EXTERNAL_DIRECTORY_STATES, input.external_directory)) {
        return fail('authConfig.identity.external_directory: invalid enum value');
    }
    if (typeof input.local_enrollment_enabled !== 'boolean') return fail('authConfig.identity.local_enrollment_enabled: expected boolean');
    if (typeof input.password_reset_enabled !== 'boolean') return fail('authConfig.identity.password_reset_enabled: expected boolean');
    if (typeof input.factor_management_enabled !== 'boolean') return fail('authConfig.identity.factor_management_enabled: expected boolean');
    if (!isOneOf(RECOVERY_METHODS, input.recovery_method)) {
        return fail('authConfig.identity.recovery_method: invalid enum value');
    }
    return ok(input as unknown as IdentityConfig);
}

export const demoPersonaSchema: SchemaLike<DemoPersona> = createSchema(validateDemoPersona);
export const authUserSchema: SchemaLike<AuthUser> = createSchema(validateAuthUser);

export const tokenResponseSchema: SchemaLike<TokenResponse> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('tokenResponse: expected object');
    if (typeof input.access_token !== 'string') return fail('tokenResponse.access_token: expected string');
    if (typeof input.token_type !== 'string') return fail('tokenResponse.token_type: expected string');
    if (!isNullableOptionalString(input.post_login_redirect_to)) {
        return fail('tokenResponse.post_login_redirect_to: expected string | null | undefined');
    }
    const parsedUser = validateAuthUser(input.user);
    if (!parsedUser.success) return fail(parsedUser.error.message);
    return ok({ ...input, user: parsedUser.data } as unknown as TokenResponse);
});

export const authConfigResponseSchema: SchemaLike<AuthConfigResponse> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('authConfig: expected object');
    if (input.identity !== undefined && input.identity !== null) {
        const parsedIdentity = validateIdentityConfig(input.identity);
        if (!parsedIdentity.success) return fail(parsedIdentity.error.message);
    }
    if (!isOneOf(AUTH_MODES, input.auth_mode)) return fail('authConfig.auth_mode: invalid enum value');
    if (typeof input.demo_login_enabled !== 'boolean') return fail('authConfig.demo_login_enabled: expected boolean');
    if (typeof input.password_login_enabled !== 'boolean') return fail('authConfig.password_login_enabled: expected boolean');
    if (
        input.local_mfa_policy !== undefined
        && input.local_mfa_policy !== null
        && !isOneOf(LOCAL_MFA_POLICIES, input.local_mfa_policy)
    ) {
        return fail('authConfig.local_mfa_policy: invalid enum value');
    }
    if (input.strict_capabilities !== undefined && typeof input.strict_capabilities !== 'boolean') {
        return fail('authConfig.strict_capabilities: expected boolean');
    }
    const strictCapabilities = input.strict_capabilities ?? false;
    if (!isPlainRecord(input.sso)) return fail('authConfig.sso: expected object');
    if (typeof input.sso.enabled !== 'boolean') return fail('authConfig.sso.enabled: expected boolean');
    if (input.sso.provider !== 'entra') return fail('authConfig.sso.provider: expected "entra"');
    if (!isNullableOptionalString(input.sso.tenant_id)) return fail('authConfig.sso.tenant_id: expected string | null | undefined');
    if (!isNullableOptionalString(input.sso.client_id)) return fail('authConfig.sso.client_id: expected string | null | undefined');
    if (!isNullableOptionalString(input.sso.authority)) return fail('authConfig.sso.authority: expected string | null | undefined');
    if (!isStringArray(input.sso.scopes)) return fail('authConfig.sso.scopes: expected string[]');
    if (!isNullableOptionalString(input.sso_error)) return fail('authConfig.sso_error: expected string | null | undefined');
    if (input.demo_personas !== undefined) {
        if (!Array.isArray(input.demo_personas)) return fail('authConfig.demo_personas: expected array');
        for (const persona of input.demo_personas) {
            const parsedPersona = validateDemoPersona(persona);
            if (!parsedPersona.success) return fail(parsedPersona.error.message);
        }
    }
    return ok({
        ...input,
        strict_capabilities: strictCapabilities,
    } as unknown as AuthConfigResponse);
});

export const ssoStartResponseSchema: SchemaLike<{ nonce: string; state: string; expires_in: number }> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('ssoStart: expected object');
    if (typeof input.nonce !== 'string') return fail('ssoStart.nonce: expected string');
    if (typeof input.state !== 'string') return fail('ssoStart.state: expected string');
    if (!isFiniteNumber(input.expires_in)) return fail('ssoStart.expires_in: expected number');
    return ok(input as unknown as { nonce: string; state: string; expires_in: number });
});

export const logoutSuccessSchema: SchemaLike<{ message: string; revoked_sessions?: number }> = createSchema((input) => {
    if (!isPlainRecord(input)) return fail('logoutSuccess: expected object');
    if (typeof input.message !== 'string') return fail('logoutSuccess.message: expected string');
    if (input.revoked_sessions !== undefined && !isFiniteNumber(input.revoked_sessions)) {
        return fail('logoutSuccess.revoked_sessions: expected number');
    }
    return ok(input as unknown as { message: string; revoked_sessions?: number });
});
