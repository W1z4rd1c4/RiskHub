import { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { AuthFrame } from '@/components/layout/AuthFrame';
import { Button } from '@/components/ui/button';
import { Spinner } from '@/components/ui/state';
import { authApi, type TokenResponse } from '@/services/authApi';
import { entraAuth } from '@/services/entraAuth';
import { applyAuthenticatedSession, clearExplicitLogoutSuppressed } from '@/services/session';
import { useTranslation } from '@/i18n/hooks';
import { logError } from '@/services/logger';

type SsoCallbackFlightOutcome =
    | { kind: 'cancelled' }
    | { kind: 'redirect'; to: string }
    | { kind: 'authenticated'; tokenResponse: TokenResponse };

interface SsoCallbackFlightEntry {
    key: string;
    promise: Promise<SsoCallbackFlightOutcome>;
}

let activeCallbackMounts = 0;
let inFlightSsoCallback: SsoCallbackFlightEntry | null = null;

function getSsoCallbackFlightKey(routeLocation: { pathname: string; search: string; hash: string }): string {
    const windowLocation =
        typeof window !== 'undefined'
            ? `${window.location.pathname}${window.location.search}${window.location.hash}`
            : '';
    const routePart = `${routeLocation.pathname}${routeLocation.search}${routeLocation.hash}`;
    return `${windowLocation}|${routePart}`;
}

function runSingleFlightSsoCallback(flightKey: string): Promise<SsoCallbackFlightOutcome> {
    if (inFlightSsoCallback?.key === flightKey) {
        return inFlightSsoCallback.promise;
    }

    const entry: SsoCallbackFlightEntry = {
        key: flightKey,
        promise: Promise.resolve({ kind: 'cancelled' }),
    };

    const flight = (async (): Promise<SsoCallbackFlightOutcome> => {
        const result = await entraAuth.handleRedirect();
        // Allow synchronous StrictMode unmount+remount cycles to settle before deciding
        // whether all mounts have genuinely departed or a newer callback superseded this flight.
        await Promise.resolve();
        if (activeCallbackMounts === 0 || inFlightSsoCallback !== entry) {
            return { kind: 'cancelled' };
        }

        const idToken = result?.idToken;
        if (!idToken) {
            return { kind: 'redirect', to: '/login' };
        }
        if (!result?.state) {
            return { kind: 'redirect', to: '/login?authError=sso_callback_failed' };
        }

        const tokenResponse = await authApi.ssoExchange(idToken, result.state);
        if (activeCallbackMounts === 0 || inFlightSsoCallback !== entry) {
            return { kind: 'cancelled' };
        }
        return { kind: 'authenticated', tokenResponse };
    })().finally(() => {
        if (inFlightSsoCallback === entry) {
            inFlightSsoCallback = null;
        }
    });

    entry.promise = flight;
    inFlightSsoCallback = entry;
    return flight;
}

export default function SsoCallbackPage() {
    const navigate = useNavigate();
    const location = useLocation();
    const { t } = useTranslation('auth');
    const [errorKey, setErrorKey] = useState<string | null>(null);
    const flightKey = getSsoCallbackFlightKey(location);

    useEffect(() => {
        let cancelled = false;
        activeCallbackMounts += 1;

        const run = async () => {
            try {
                const outcome = await runSingleFlightSsoCallback(flightKey);
                if (cancelled || outcome.kind === 'cancelled') return;

                if (outcome.kind === 'redirect') {
                    void navigate(outcome.to, { replace: true });
                    return;
                }

                clearExplicitLogoutSuppressed();
                const target = applyAuthenticatedSession(outcome.tokenResponse);
                void navigate(target, { replace: true });
            } catch (error) {
                logError('SSO callback exchange failed.', error);
                if (cancelled) return;
                setErrorKey('sso_callback.exchange_failed');
            }
        };

        void run();

        return () => {
            cancelled = true;
            activeCallbackMounts = Math.max(0, activeCallbackMounts - 1);
        };
    }, [navigate, flightKey]);

    if (errorKey) {
        return (
            <AuthFrame title={t('sso_callback.sign_in_failed_title')} error={t(errorKey)}>
                <Button variant="accent" className="w-full" onClick={() => { void navigate('/login', { replace: true }); }}>
                    {t('sso_callback.back_to_login')}
                </Button>
            </AuthFrame>
        );
    }

    return (
        <AuthFrame title={t('sso_callback.signing_in_title')} busy status={t('sso_callback.signing_in_subtitle')}>
            <div className="flex justify-center py-2">
                <Spinner size="lg" />
            </div>
        </AuthFrame>
    );
}
