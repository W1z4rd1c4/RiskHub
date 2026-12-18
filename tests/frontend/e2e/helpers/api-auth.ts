const DEFAULT_API_BASE_URL = 'http://localhost:8000';

export interface DemoTokenOptions {
    email: string;
    fallbackUserIds?: number[];
    forceRefresh?: boolean;
    useCache?: boolean;
}

const DEMO_TOKEN_OPTIONS_BY_ACCOUNT_NAME: Record<string, DemoTokenOptions> = {
    'System Admin': { email: 'admin@riskhub.local', fallbackUserIds: [1] },
    'Anna Kowalski': { email: 'cro@riskhub.local', fallbackUserIds: [2] },
    'Petra Svobodová': { email: 'risk.manager@riskhub.local', fallbackUserIds: [3] },
    'Klára Černá': { email: 'ciso@riskhub.local' },
    'Eva Králová': { email: 'ops.head@riskhub.local', fallbackUserIds: [4] },
    'Martin Procházka': { email: 'fin.head@riskhub.local', fallbackUserIds: [5] },
    'Tomáš Novotný': { email: 'it.head@riskhub.local', fallbackUserIds: [6] },
    'Jana Horáková': { email: 'ops.analyst@riskhub.local', fallbackUserIds: [7] },
    'Lukáš Dvořák': { email: 'fin.analyst@riskhub.local', fallbackUserIds: [8] },
    'Barbora Němcová': { email: 'it.analyst@riskhub.local', fallbackUserIds: [9] },
};

const RISK_MANAGER_TOKEN_OPTIONS: DemoTokenOptions = {
    email: 'risk.manager@riskhub.local',
    fallbackUserIds: [3],
};

const TOKEN_EXPIRY_SAFETY_MARGIN_MS = 60_000;
const DEFAULT_OPAQUE_TOKEN_TTL_MS = 10 * 60_000;

interface CachedDemoToken {
    token: string;
    expiresAtMs: number;
}

const demoLoginConfigVerifiedByBaseUrl = new Set<string>();
const demoTokenCache = new Map<string, CachedDemoToken>();
const demoTokenInFlight = new Map<string, Promise<string>>();
let cacheGeneration = 0;

function shouldUseDemoTokenCache(useCache?: boolean): boolean {
    return useCache === true;
}

function parseJwtExpiryMs(token: string): number | null {
    const parts = token.split('.');
    if (parts.length !== 3 || !parts[1]) {
        return null;
    }
    try {
        const decoded = Buffer.from(parts[1], 'base64url').toString('utf8');
        const payload = JSON.parse(decoded) as { exp?: unknown };
        if (typeof payload.exp === 'number' && Number.isFinite(payload.exp)) {
            return payload.exp * 1000;
        }
    } catch {
        return null;
    }
    return null;
}

function resolveCachedExpiryMs(token: string, nowMs: number): number {
    const jwtExpMs = parseJwtExpiryMs(token);
    if (jwtExpMs !== null) {
        return jwtExpMs - TOKEN_EXPIRY_SAFETY_MARGIN_MS;
    }
    return nowMs + DEFAULT_OPAQUE_TOKEN_TTL_MS;
}

function buildTokenCacheKey(apiBase: string, email: string): string {
    return `${apiBase}::${email.trim().toLowerCase()}`;
}

/**
 * Clear cached demo access tokens and preflight auth config state.
 * Call in tests that intentionally invalidate sessions, revoke tokens, or reset auth mode.
 */
export function clearDemoTokenCache(email?: string): void {
    cacheGeneration += 1;
    if (email === undefined) {
        demoTokenCache.clear();
        demoTokenInFlight.clear();
        demoLoginConfigVerifiedByBaseUrl.clear();
        return;
    }
    const suffix = `::${email.trim().toLowerCase()}`;
    for (const key of demoTokenCache.keys()) {
        if (key.endsWith(suffix)) {
            demoTokenCache.delete(key);
        }
    }
    for (const key of demoTokenInFlight.keys()) {
        if (key.endsWith(suffix)) {
            demoTokenInFlight.delete(key);
        }
    }
}

export interface VendorLookup {
    id: number;
    is_archived?: boolean;
    outsourcing_owner_user_id?: number | null;
    identifier_type?: string | null;
    identifier_value?: string | null;
    replaceability?: string | null;
}

export interface RiskLookup {
    id: number;
    status: string;
    is_archived?: boolean;
}

export interface ControlLookup {
    id: number;
    status: string;
    is_archived?: boolean;
}

export interface KRILookup {
    id: number;
    is_archived?: boolean;
}

export interface NotificationLookup {
    id: number;
    type: string;
    title: string;
    message: string;
    is_read: boolean;
}

interface NotificationListResponse {
    items: NotificationLookup[];
    total: number;
    unread_count: number;
}

function matchesArchiveState(
    item: { status: string; is_archived?: boolean },
    desiredStatus: 'active' | 'archived',
): boolean {
    if (desiredStatus === 'archived') {
        return item.is_archived === true;
    }
    return item.status === 'active' && item.is_archived !== true;
}

function matchesVendorArchived(
    item: { is_archived?: boolean },
    archived: boolean,
): boolean {
    return archived ? item.is_archived === true : item.is_archived !== true;
}

export function getApiBaseUrl(): string {
    return process.env.BACKEND_URL || DEFAULT_API_BASE_URL;
}

export function getDemoTokenOptionsByAccountName(accountName: string): DemoTokenOptions {
    const options = DEMO_TOKEN_OPTIONS_BY_ACCOUNT_NAME[accountName];
    if (!options) {
        throw new Error(`No demo token mapping defined for account '${accountName}'`);
    }
    return options;
}

export async function getDemoTokenByAccountName(accountName: string): Promise<string> {
    return getDemoToken(getDemoTokenOptionsByAccountName(accountName));
}

async function ensureDemoLoginEnabled(apiBase: string): Promise<void> {
    if (demoLoginConfigVerifiedByBaseUrl.has(apiBase)) {
        return;
    }

    // Preflight: demo login is only available in hybrid dev mode.
    try {
        const res = await fetch(`${apiBase}/api/v1/auth/config`);
        if (res.ok) {
            const body = await res.json() as { demo_login_enabled?: unknown; auth_mode?: unknown };
            if (body && typeof body === 'object' && body.demo_login_enabled === false) {
                throw new Error(
                    `Demo login is disabled (auth_mode=${String(body.auth_mode)}). ` +
                    'Start backend with AUTH_MODE=hybrid_dev and demo auth enabled.',
                );
            }
            if (body && typeof body === 'object' && body.demo_login_enabled === true) {
                demoLoginConfigVerifiedByBaseUrl.add(apiBase);
            }
        }
    } catch (e) {
        // If the config endpoint is unavailable or returns an unexpected response, fall back
        // to probing the demo-login endpoints directly.
        if (e instanceof Error && e.message.startsWith('Demo login is disabled')) {
            throw e;
        }
    }
}

export async function getDemoToken(options: DemoTokenOptions): Promise<string> {
    const { email, fallbackUserIds = [], forceRefresh = false, useCache } = options;
    const apiBase = getApiBaseUrl();
    const cacheKey = buildTokenCacheKey(apiBase, email);
    const cacheEnabled = shouldUseDemoTokenCache(useCache);

    if (cacheEnabled && !forceRefresh) {
        const cached = demoTokenCache.get(cacheKey);
        if (cached && Date.now() < cached.expiresAtMs) {
            return cached.token;
        }
        if (cached) {
            demoTokenCache.delete(cacheKey);
        }
        const pending = demoTokenInFlight.get(cacheKey);
        if (pending) {
            return pending;
        }
    }

    const requestGeneration = cacheGeneration;
    const fetchPromise = (async (): Promise<string> => {
        await ensureDemoLoginEnabled(apiBase);

        const candidates: Array<{ url: string; body?: Record<string, string> }> = [
            { url: `${apiBase}/api/v1/auth/demo-login`, body: { email } },
            ...fallbackUserIds.map((id) => ({ url: `${apiBase}/api/v1/auth/demo-login/${id}` })),
        ];

        for (const candidate of candidates) {
            const response = await fetch(candidate.url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(candidate.body ?? {}),
            });
            if (!response.ok) continue;
            const data = await response.json() as { access_token?: string };
            if (data.access_token) {
                if (cacheEnabled && requestGeneration === cacheGeneration) {
                    const nowMs = Date.now();
                    const expiresAtMs = resolveCachedExpiryMs(data.access_token, nowMs);
                    if (expiresAtMs > nowMs) {
                        demoTokenCache.set(cacheKey, { token: data.access_token, expiresAtMs });
                    } else {
                        demoTokenCache.delete(cacheKey);
                    }
                }
                return data.access_token;
            }
        }

        throw new Error(`Failed to get API token for ${email} via demo-login endpoints`);
    })();

    if (!cacheEnabled) {
        return fetchPromise;
    }

    demoTokenInFlight.set(cacheKey, fetchPromise);
    try {
        return await fetchPromise;
    } finally {
        if (demoTokenInFlight.get(cacheKey) === fetchPromise) {
            demoTokenInFlight.delete(cacheKey);
        }
    }
}

async function fetchWithDemoToken(
    tokenOptions: DemoTokenOptions,
    url: string,
    init: Omit<RequestInit, 'headers'> & { headers?: Record<string, string> } = {},
): Promise<Response> {
    const buildInit = (token: string): RequestInit => ({
        ...init,
        headers: {
            ...init.headers,
            Authorization: `Bearer ${token}`,
        },
    });

    const token = await getDemoToken({ ...tokenOptions, useCache: true });
    const response = await fetch(url, buildInit(token));
    if (response.status !== 401) {
        return response;
    }

    await response.body?.cancel().catch(() => undefined);
    clearDemoTokenCache(tokenOptions.email);
    const refreshedToken = await getDemoToken({ ...tokenOptions, useCache: true, forceRefresh: true });
    return fetch(url, buildInit(refreshedToken));
}

export async function listNotificationsByAccountName(accountName: string): Promise<NotificationLookup[]> {
    const apiBase = getApiBaseUrl();
    const tokenOptions = getDemoTokenOptionsByAccountName(accountName);
    const params = new URLSearchParams({
        skip: '0',
        limit: '50',
        unread_only: 'false',
    });
    const response = await fetchWithDemoToken(
        tokenOptions,
        `${apiBase}/api/v1/notifications?${params.toString()}`,
    );
    if (!response.ok) {
        throw new Error(`Failed to load notifications for '${accountName}': ${response.status}`);
    }
    const body = await response.json() as NotificationListResponse;
    return body.items;
}

export async function waitForNotificationByAccountName(
    accountName: string,
    matcher: (notification: NotificationLookup) => boolean,
    options: { timeoutMs?: number; intervalMs?: number } = {},
): Promise<NotificationLookup> {
    const timeoutMs = options.timeoutMs ?? 30000;
    const intervalMs = options.intervalMs ?? 1000;
    const deadline = Date.now() + timeoutMs;
    let lastNotifications: NotificationLookup[] = [];

    while (Date.now() < deadline) {
        lastNotifications = await listNotificationsByAccountName(accountName);
        const match = lastNotifications.find(matcher);
        if (match) {
            return match;
        }
        await new Promise(resolve => setTimeout(resolve, intervalMs));
    }

    const observed = lastNotifications.map(notification => `${notification.type}:${notification.title}`).join(', ') || 'none';
    throw new Error(`Timed out waiting for notification for '${accountName}'. Observed notifications: ${observed}`);
}

export async function getVendorByRegistration(registrationId: string): Promise<VendorLookup | null> {
    const apiBase = getApiBaseUrl();
    const params = new URLSearchParams({
        search: registrationId,
        include_archived: 'true',
        limit: '50',
    });
    const response = await fetchWithDemoToken(
        RISK_MANAGER_TOKEN_OPTIONS,
        `${apiBase}/api/v1/vendors?${params.toString()}`,
    );
    if (!response.ok) {
        throw new Error(`Failed to load vendors for ${registrationId}: ${response.status}`);
    }
    const body = await response.json() as {
        items: Array<VendorLookup & { registration_id: string }>;
    };
    const vendor = body.items.find((item) => item.registration_id === registrationId);
    return vendor ?? null;
}

export async function ensureVendorArchived(registrationId: string, archived: boolean): Promise<number> {
    const apiBase = getApiBaseUrl();
    const vendor = await getVendorByRegistration(registrationId);
    if (!vendor) {
        throw new Error(`Vendor ${registrationId} not found`);
    }

    if (matchesVendorArchived(vendor, archived)) {
        return vendor.id;
    }

    if (archived) {
        const archiveResponse = await fetchWithDemoToken(
            RISK_MANAGER_TOKEN_OPTIONS,
            `${apiBase}/api/v1/vendors/${vendor.id}`,
            { method: 'DELETE' },
        );
        if (!(archiveResponse.ok || archiveResponse.status === 204)) {
            throw new Error(`Failed to archive vendor ${vendor.id}: ${archiveResponse.status}`);
        }
    } else {
        const restoreResponse = await fetchWithDemoToken(
            RISK_MANAGER_TOKEN_OPTIONS,
            `${apiBase}/api/v1/vendors/${vendor.id}/restore`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({}),
            },
        );
        if (!restoreResponse.ok) {
            throw new Error(`Failed to restore vendor ${vendor.id}: ${restoreResponse.status}`);
        }
    }

    return vendor.id;
}

export async function getRiskByCode(code: string): Promise<RiskLookup | null> {
    const apiBase = getApiBaseUrl();
    const params = new URLSearchParams({
        search: code,
        include_archived: 'true',
        limit: '50',
    });
    const response = await fetchWithDemoToken(
        RISK_MANAGER_TOKEN_OPTIONS,
        `${apiBase}/api/v1/risks?${params.toString()}`,
    );
    if (!response.ok) {
        throw new Error(`Failed to load risks for ${code}: ${response.status}`);
    }
    const body = await response.json() as {
        items: Array<{ id: number; risk_id_code: string; status: string; is_archived?: boolean }>;
    };
    const risk = body.items.find((item) => item.risk_id_code === code);
    return risk ? { id: risk.id, status: risk.status, is_archived: risk.is_archived } : null;
}

export async function ensureRiskStatus(code: string, status: 'active' | 'archived'): Promise<number> {
    const apiBase = getApiBaseUrl();
    const risk = await getRiskByCode(code);
    if (!risk) {
        throw new Error(`Risk ${code} not found`);
    }

    if (matchesArchiveState(risk, status)) {
        return risk.id;
    }

    if (status === 'archived') {
        const params = new URLSearchParams({ reason: 'E2E: ensure archived state' });
        const archiveResponse = await fetchWithDemoToken(
            RISK_MANAGER_TOKEN_OPTIONS,
            `${apiBase}/api/v1/risks/${risk.id}?${params.toString()}`,
            { method: 'DELETE' },
        );
        if (!archiveResponse.ok && archiveResponse.status !== 204) {
            throw new Error(`Failed to archive risk ${risk.id}: ${archiveResponse.status}`);
        }
    } else {
        const restoreResponse = await fetchWithDemoToken(
            RISK_MANAGER_TOKEN_OPTIONS,
            `${apiBase}/api/v1/risks/${risk.id}/restore`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({}),
            },
        );
        if (!restoreResponse.ok) {
            throw new Error(`Failed to restore risk ${risk.id}: ${restoreResponse.status}`);
        }
    }

    const updated = await getRiskByCode(code);
    if (!updated) {
        throw new Error(`Risk ${code} not found after status update`);
    }
    if (!matchesArchiveState(updated, status)) {
        throw new Error(
            `Risk ${code} expected status=${status} but got status=${updated.status} ` +
            `is_archived=${String(updated.is_archived)}`,
        );
    }

    return risk.id;
}

export async function getControlByName(name: string): Promise<ControlLookup | null> {
    const apiBase = getApiBaseUrl();
    const params = new URLSearchParams({
        search: name,
        include_archived: 'true',
        limit: '50',
    });
    const response = await fetchWithDemoToken(
        RISK_MANAGER_TOKEN_OPTIONS,
        `${apiBase}/api/v1/controls?${params.toString()}`,
    );
    if (!response.ok) {
        throw new Error(`Failed to load controls for ${name}: ${response.status}`);
    }
    const body = await response.json() as {
        items: Array<{ id: number; name: string; status: string; is_archived?: boolean }>;
    };
    const control = body.items.find((item) => item.name === name);
    return control ? { id: control.id, status: control.status, is_archived: control.is_archived } : null;
}

export async function ensureControlStatus(name: string, status: 'active' | 'archived'): Promise<number> {
    const apiBase = getApiBaseUrl();
    const control = await getControlByName(name);
    if (!control) {
        throw new Error(`Control '${name}' not found`);
    }

    if (matchesArchiveState(control, status)) {
        return control.id;
    }

    if (status === 'archived') {
        const params = new URLSearchParams({ reason: 'E2E: ensure archived state' });
        const archiveResponse = await fetchWithDemoToken(
            RISK_MANAGER_TOKEN_OPTIONS,
            `${apiBase}/api/v1/controls/${control.id}?${params.toString()}`,
            { method: 'DELETE' },
        );
        if (!archiveResponse.ok && archiveResponse.status !== 204) {
            throw new Error(`Failed to archive control ${control.id}: ${archiveResponse.status}`);
        }
    } else {
        const restoreResponse = await fetchWithDemoToken(
            RISK_MANAGER_TOKEN_OPTIONS,
            `${apiBase}/api/v1/controls/${control.id}/restore`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({}),
            },
        );
        if (!restoreResponse.ok) {
            throw new Error(`Failed to restore control ${control.id}: ${restoreResponse.status}`);
        }
    }

    const updated = await getControlByName(name);
    if (!updated) {
        throw new Error(`Control '${name}' not found after status update`);
    }
    if (!matchesArchiveState(updated, status)) {
        throw new Error(
            `Control '${name}' expected status=${status} but got status=${updated.status} ` +
            `is_archived=${String(updated.is_archived)}`,
        );
    }

    return control.id;
}

export async function getKRIByMetricName(metricName: string): Promise<KRILookup | null> {
    const apiBase = getApiBaseUrl();
    const params = new URLSearchParams({
        search: metricName,
        include_archived: 'true',
        size: '50',
    });
    const response = await fetchWithDemoToken(
        RISK_MANAGER_TOKEN_OPTIONS,
        `${apiBase}/api/v1/kris?${params.toString()}`,
    );
    if (!response.ok) {
        throw new Error(`Failed to load KRIs for ${metricName}: ${response.status}`);
    }
    const body = await response.json() as { items: Array<{ id: number; metric_name: string; is_archived?: boolean }> };
    const kri = body.items.find((item) => item.metric_name === metricName);
    return kri ? { id: kri.id, is_archived: kri.is_archived } : null;
}

export async function linkVendorToRisk(vendorId: number, riskId: number): Promise<void> {
    const apiBase = getApiBaseUrl();
    const response = await fetchWithDemoToken(
        RISK_MANAGER_TOKEN_OPTIONS,
        `${apiBase}/api/v1/vendors/${vendorId}/linked-risks`,
        {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ risk_id: riskId }),
        },
    );
    if (!response.ok && response.status !== 400) {
        throw new Error(`Failed to link vendor ${vendorId} to risk ${riskId}: ${response.status}`);
    }
}

export async function linkVendorToControl(vendorId: number, controlId: number): Promise<void> {
    const apiBase = getApiBaseUrl();
    const response = await fetchWithDemoToken(
        RISK_MANAGER_TOKEN_OPTIONS,
        `${apiBase}/api/v1/vendors/${vendorId}/linked-controls`,
        {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ control_id: controlId }),
        },
    );
    if (!response.ok && response.status !== 400) {
        throw new Error(`Failed to link vendor ${vendorId} to control ${controlId}: ${response.status}`);
    }
}

export async function linkVendorToKRI(vendorId: number, kriId: number): Promise<void> {
    const apiBase = getApiBaseUrl();
    const response = await fetchWithDemoToken(
        RISK_MANAGER_TOKEN_OPTIONS,
        `${apiBase}/api/v1/vendors/${vendorId}/linked-kris`,
        {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ kri_id: kriId }),
        },
    );
    if (!response.ok && response.status !== 400) {
        throw new Error(`Failed to link vendor ${vendorId} to KRI ${kriId}: ${response.status}`);
    }
}

export async function unlinkVendorFromKRI(vendorId: number, kriId: number): Promise<void> {
    const apiBase = getApiBaseUrl();
    const response = await fetchWithDemoToken(
        RISK_MANAGER_TOKEN_OPTIONS,
        `${apiBase}/api/v1/vendors/${vendorId}/linked-kris/${kriId}`,
        { method: 'DELETE' },
    );
    if (!response.ok && response.status !== 404) {
        throw new Error(`Failed to unlink vendor ${vendorId} from KRI ${kriId}: ${response.status}`);
    }
}

export async function setVendorFlags(
    vendorId: number,
    flags: {
        dora_relevant: boolean;
        supports_important_core_insurance_function: boolean;
        is_significant_vendor: boolean;
    },
): Promise<void> {
    const apiBase = getApiBaseUrl();
    const response = await fetchWithDemoToken(
        RISK_MANAGER_TOKEN_OPTIONS,
        `${apiBase}/api/v1/vendors/${vendorId}`,
        {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(flags),
        },
    );
    if (!response.ok) {
        throw new Error(`Failed to update vendor flags for ${vendorId}: ${response.status}`);
    }
}
