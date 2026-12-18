import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { StrictMode } from 'react';
import { createTestQueryClient } from '@test/queryClient';

import { useAdaptivePollingQuery } from '@/hooks/useAdaptivePollingQuery';

function createWrapper() {
    const queryClient = createTestQueryClient();

    return function Wrapper({ children }: { children: React.ReactNode }) {
        return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
    };
}

function TestHarness({
    pollMs,
    queryFn,
}: {
    pollMs: number;
    queryFn: ({ signal }: { signal?: AbortSignal }) => Promise<{ value: number }>;
}) {
    const query = useAdaptivePollingQuery({
        queryKey: ['adaptivePollingTest'],
        queryFn,
        pollMs,
    });

    return (
        <div>
            <span data-testid="value">{query.data?.value ?? -1}</span>
            <span data-testid="poll-ms">{query.currentPollMs ?? 'stopped'}</span>
            <button onClick={() => { void query.refresh(); }} type="button">
                refresh
            </button>
        </div>
    );
}

describe('useAdaptivePollingQuery', () => {
    beforeEach(() => {
        Object.defineProperty(document, 'visibilityState', {
            configurable: true,
            value: 'visible',
        });
    });

    afterEach(() => {
        Object.defineProperty(document, 'visibilityState', {
            configurable: true,
            value: 'visible',
        });
    });

    it('pauses while hidden and refetches immediately when visible again once stale', async () => {
        let calls = 0;
        const queryFn = () => {
            calls += 1;
            return Promise.resolve({ value: calls });
        };

        render(<TestHarness pollMs={20} queryFn={queryFn} />, { wrapper: createWrapper() });

        await waitFor(() => expect(screen.getByTestId('value')).toHaveTextContent('1'));

        Object.defineProperty(document, 'visibilityState', {
            configurable: true,
            value: 'hidden',
        });
        document.dispatchEvent(new Event('visibilitychange'));

        await act(async () => {
            await new Promise((resolve) => setTimeout(resolve, 40));
        });
        expect(screen.getByTestId('poll-ms')).toHaveTextContent('stopped');

        Object.defineProperty(document, 'visibilityState', {
            configurable: true,
            value: 'visible',
        });
        document.dispatchEvent(new Event('visibilitychange'));

        await waitFor(() => expect(screen.getByTestId('poll-ms')).toHaveTextContent('20'));
        await waitFor(() => expect(calls).toBeGreaterThanOrEqual(2));
    });

    it('skips immediate refetch on visibilitychange when data is still fresh within pollMs', async () => {
        let calls = 0;
        const queryFn = () => {
            calls += 1;
            return Promise.resolve({ value: calls });
        };

        render(<TestHarness pollMs={60_000} queryFn={queryFn} />, { wrapper: createWrapper() });

        await waitFor(() => expect(screen.getByTestId('value')).toHaveTextContent('1'));
        expect(calls).toBe(1);

        act(() => {
            Object.defineProperty(document, 'visibilityState', {
                configurable: true,
                value: 'hidden',
            });
            document.dispatchEvent(new Event('visibilitychange'));
        });
        expect(screen.getByTestId('poll-ms')).toHaveTextContent('stopped');

        act(() => {
            Object.defineProperty(document, 'visibilityState', {
                configurable: true,
                value: 'visible',
            });
            document.dispatchEvent(new Event('visibilitychange'));
        });

        await act(async () => {
            await new Promise((resolve) => setTimeout(resolve, 30));
        });
        expect(screen.getByTestId('poll-ms')).toHaveTextContent('60000');
        expect(calls).toBe(1);
    });

    it('backs off after errors and resets the interval after a manual refresh', async () => {
        let shouldFail = true;
        const queryFn = () => {
            if (shouldFail) {
                return Promise.reject(new Error('boom'));
            }
            return Promise.resolve({ value: 2 });
        };

        render(<TestHarness pollMs={20} queryFn={queryFn} />, { wrapper: createWrapper() });

        await waitFor(() => expect(screen.getByTestId('poll-ms')).toHaveTextContent('40'));

        shouldFail = false;
        fireEvent.click(screen.getByRole('button', { name: 'refresh' }));

        await waitFor(() => expect(screen.getByTestId('value')).toHaveTextContent('2'));
        expect(screen.getByTestId('poll-ms')).toHaveTextContent('20');
    });

    it('does not double-increment backoff in StrictMode after the first failure', async () => {
        const queryFn = () => {
            return Promise.reject(new Error('boom'));
        };

        render(
            <StrictMode>
                <TestHarness pollMs={20} queryFn={queryFn} />
            </StrictMode>,
            { wrapper: createWrapper() }
        );

        await waitFor(() => expect(screen.getByTestId('poll-ms')).toHaveTextContent('40'));
    });

    it('does not overlap requests while a fetch is still running', async () => {
        let resolveFetch!: (value: { value: number }) => void;
        let callCount = 0;
        const queryFn = () => {
            callCount += 1;
            return new Promise<{ value: number }>((resolve) => {
                resolveFetch = resolve;
            });
        };

        render(<TestHarness pollMs={20} queryFn={queryFn} />, { wrapper: createWrapper() });

        await waitFor(() => expect(callCount).toBe(1));

        await act(async () => {
            await new Promise((resolve) => setTimeout(resolve, 60));
        });
        expect(callCount).toBe(1);

        resolveFetch?.({ value: 3 });
        await waitFor(() => expect(screen.getByTestId('value')).toHaveTextContent('3'));
    });
});
