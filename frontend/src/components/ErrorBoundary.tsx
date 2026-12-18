import { Component, type ErrorInfo, type ReactNode } from 'react';

import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import i18n from '@/i18n';
import { logError } from '@/services/logger';

type ErrorBoundaryProps = {
    children: ReactNode;
    resetKey?: string;
};

type ErrorBoundaryState = {
    error: Error | null;
};

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
    state: ErrorBoundaryState = {
        error: null,
    };

    static getDerivedStateFromError(error: Error): ErrorBoundaryState {
        return { error };
    }

    componentDidCatch(error: Error, errorInfo: ErrorInfo) {
        logError('ErrorBoundary caught render error', {
            error,
            componentStack: errorInfo.componentStack,
        });
    }

    componentDidUpdate(previousProps: ErrorBoundaryProps) {
        if (this.state.error && previousProps.resetKey !== this.props.resetKey) {
            this.setState({ error: null });
        }
    }

    private reset = () => {
        this.setState({ error: null });
    };

    render() {
        if (!this.state.error) {
            return this.props.children;
        }

        const title = i18n.t('error_boundary.title');
        const description = i18n.t('error_boundary.description');
        const retryLabel = i18n.t('actions.retry');

        return (
            <section
                role="alert"
                aria-labelledby="route-error-boundary-title"
                aria-describedby="route-error-boundary-description"
                className="flex min-h-screen items-center justify-center bg-background p-6 text-foreground"
            >
                {/* DS-20 / D5: the canonical glass card surface, not an ad hoc card fill. */}
                <Card className="w-full max-w-md">
                    <h1 id="route-error-boundary-title" className="text-xl font-semibold">
                        {title}
                    </h1>
                    <p id="route-error-boundary-description" className="mt-2 text-sm text-muted-foreground">
                        {description}
                    </p>
                    <Button variant="accent" onClick={this.reset} className="mt-4">
                        {retryLabel}
                    </Button>
                </Card>
            </section>
        );
    }
}
