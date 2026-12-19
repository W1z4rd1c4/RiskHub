import { useCallback, useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n/hooks';
import { dashboardApi } from '@/services/dashboardApi';
import { logError } from '@/services/logger';

import {
    getCurrentQuarterSelection,
    getPreviousQuarter,
    isAfterQuarter,
    isCompareQuarterInvalid,
    parseQuarterLabel,
    toQuarterLabel,
    type QuarterlyData,
} from './quarterlyComparisonPresentation';

export function useQuarterlyComparisonData() {
    const { t } = useTranslation('dashboard');
    const [data, setData] = useState<QuarterlyData | null>(null);
    const [isLoading, setIsLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [availableYears, setAvailableYears] = useState<number[]>([]);
    const [actualCurrentYear, setActualCurrentYear] = useState<number | null>(null);
    const [actualCurrentQuarter, setActualCurrentQuarter] = useState<number | null>(null);
    const [currentYear, setCurrentYear] = useState<number | null>(null);
    const [currentQuarter, setCurrentQuarter] = useState<number | null>(null);
    const [compareYear, setCompareYear] = useState<number | null>(null);
    const [compareQuarter, setCompareQuarter] = useState<number | null>(null);

    const comparisonRequestRef = useRef(0);

    const currentQuarterLabel = currentYear && currentQuarter
        ? toQuarterLabel(currentYear, currentQuarter)
        : undefined;
    const compareQuarterLabel = compareYear && compareQuarter
        ? toQuarterLabel(compareYear, compareQuarter)
        : undefined;

    const fetchData = useCallback(async () => {
        const requestId = ++comparisonRequestRef.current;
        setIsLoading(true);
        setError(null);
        try {
            const result = await dashboardApi.fetchQuarterlyComparison(currentQuarterLabel, compareQuarterLabel);
            if (comparisonRequestRef.current !== requestId) {
                return;
            }
            setData(result);
        } catch (err) {
            if (comparisonRequestRef.current !== requestId) {
                return;
            }
            logError('Failed to fetch quarterly comparison:', err);
            setError(t('errors.load_failed'));
        } finally {
            if (comparisonRequestRef.current === requestId) {
                setIsLoading(false);
            }
        }
    }, [compareQuarterLabel, currentQuarterLabel, t]);

    useEffect(() => {
        let cancelled = false;
        async function init() {
            try {
                const periods = await dashboardApi.fetchAvailablePeriods();
                if (cancelled) return;
                setAvailableYears(periods.years);
                const { year, quarter } = parseQuarterLabel(periods.current_quarter);
                setActualCurrentYear(year);
                setActualCurrentQuarter(quarter);
                setCurrentYear(year);
                setCurrentQuarter(quarter);
                const previous = getPreviousQuarter(year, quarter);
                setCompareYear(previous.year);
                setCompareQuarter(previous.quarter);
            } catch (err) {
                if (cancelled) return;
                logError('Failed to fetch available periods:', err);
                const { year, quarter } = getCurrentQuarterSelection();
                const previous = getPreviousQuarter(year, quarter);
                setAvailableYears(Array.from(new Set([previous.year, year])).sort((a, b) => a - b));
                setActualCurrentYear(year);
                setActualCurrentQuarter(quarter);
                setCurrentYear(year);
                setCurrentQuarter(quarter);
                setCompareYear(previous.year);
                setCompareQuarter(previous.quarter);
            }
        }
        void init();
        return () => {
            cancelled = true;
        };
    }, []);

    useEffect(() => {
        if (!actualCurrentYear || !actualCurrentQuarter || !currentYear || !currentQuarter) {
            return;
        }
        if (isAfterQuarter(currentYear, currentQuarter, actualCurrentYear, actualCurrentQuarter)) {
            setCurrentYear(actualCurrentYear);
            setCurrentQuarter(actualCurrentQuarter);
        }
    }, [actualCurrentQuarter, actualCurrentYear, currentQuarter, currentYear]);

    useEffect(() => {
        if (!currentYear || !currentQuarter || !compareYear || !compareQuarter) {
            return;
        }
        if (isCompareQuarterInvalid(compareYear, compareQuarter, currentYear, currentQuarter)) {
            const previous = getPreviousQuarter(currentYear, currentQuarter);
            setCompareYear(previous.year);
            setCompareQuarter(previous.quarter);
        }
    }, [compareQuarter, compareYear, currentQuarter, currentYear]);

    useEffect(() => {
        if (!currentYear || !currentQuarter || !compareYear || !compareQuarter) {
            return;
        }
        if (
            actualCurrentYear
            && actualCurrentQuarter
            && isAfterQuarter(currentYear, currentQuarter, actualCurrentYear, actualCurrentQuarter)
        ) {
            return;
        }
        if (isCompareQuarterInvalid(compareYear, compareQuarter, currentYear, currentQuarter)) {
            return;
        }
        void fetchData();
        return () => {
            comparisonRequestRef.current += 1;
        };
    }, [
        actualCurrentQuarter,
        actualCurrentYear,
        compareQuarter,
        compareYear,
        currentQuarter,
        currentYear,
        fetchData,
    ]);

    return {
        actualCurrentQuarter,
        actualCurrentYear,
        availableYears,
        compareQuarter,
        compareYear,
        currentQuarter,
        currentYear,
        data,
        error,
        isLoading,
        setCompareQuarter,
        setCompareYear,
        setCurrentQuarter,
        setCurrentYear,
    };
}
