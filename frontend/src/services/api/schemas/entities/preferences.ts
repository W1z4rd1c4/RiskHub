import type { UserPreferences } from '@/services/preferencesApi';
import type { SafeParseResult, SchemaLike } from '@/services/api/apiTypes';

type PlainRecord = Record<string, unknown>;

function isPlainRecord(value: unknown): value is PlainRecord {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isStringArray(value: unknown): value is string[] {
    return Array.isArray(value) && value.every((entry) => typeof entry === 'string');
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

export interface RiskFiltersPayload {
    processes: string[];
    categories: string[];
    subprocesses_by_process: Record<string, string[]>;
}

export const riskFiltersSchema: SchemaLike<RiskFiltersPayload> = createSchema((input) => {
    if (!isPlainRecord(input)) return { success: false, error: { message: 'riskFilters: expected object' } };
    if (!isStringArray(input.processes)) return { success: false, error: { message: 'riskFilters.processes: expected string[]' } };
    if (!isStringArray(input.categories)) return { success: false, error: { message: 'riskFilters.categories: expected string[]' } };
    if (!isPlainRecord(input.subprocesses_by_process)) {
        return { success: false, error: { message: 'riskFilters.subprocesses_by_process: expected object' } };
    }
    for (const [key, value] of Object.entries(input.subprocesses_by_process)) {
        if (!isStringArray(value)) {
            return { success: false, error: { message: `riskFilters.subprocesses_by_process.${key}: expected string[]` } };
        }
    }
    return { success: true, data: input as unknown as RiskFiltersPayload };
});

export const userPreferencesSchema: SchemaLike<UserPreferences> = createSchema((input) => {
    if (!isPlainRecord(input)) return { success: false, error: { message: 'userPreferences: expected object' } };
    if (input.theme !== 'light' && input.theme !== 'dark' && input.theme !== 'riskhub') {
        return { success: false, error: { message: 'userPreferences.theme: invalid enum value' } };
    }
    if (input.language !== 'en' && input.language !== 'cs') {
        return { success: false, error: { message: 'userPreferences.language: invalid enum value' } };
    }
    return { success: true, data: input as unknown as UserPreferences };
});
