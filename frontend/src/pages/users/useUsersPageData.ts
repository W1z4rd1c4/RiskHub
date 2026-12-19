import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { getSessionOwnershipSnapshot, isSessionOwnershipCurrent } from '@/services/session';
import { useUsersPageFilters } from '@/hooks/useUsersPageFilters';
import { accessApi } from '@/services/accessApi';
import { apiClient } from '@/services/apiClient';
import { logError } from '@/services/logger';
import { userDirectoryApi } from '@/services/userDirectoryApi';
import type { AccessUserRead } from '@/types/access';
import type { UserDirectoryCapabilities, UserDirectoryEntry, UserDirectoryRoleFacet } from '@/types/user';

import type { UsersPageMode } from './usersPageTypes';

export const DIRECTORY_PAGE_SIZE = 50;

interface UseUsersPageDataOptions {
    currentUserLoaded: boolean;
    departmentId?: number;
    loadDirectoryCapabilities: boolean;
    pageMode: UsersPageMode;
}

export function useUsersPageData({
    currentUserLoaded,
    departmentId,
    loadDirectoryCapabilities,
    pageMode,
}: UseUsersPageDataOptions) {
    const request = useRef<AbortController | null>(null);
    const searchDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const debouncedDirectoryQueryRef = useRef('');
    const latestSearchTermRef = useRef('');
    const [users, setUsers] = useState<AccessUserRead[]>([]);
    const [directoryUsers, setDirectoryUsers] = useState<UserDirectoryEntry[]>([]);
    const [directoryAvailableRoles, setDirectoryAvailableRoles] = useState<UserDirectoryRoleFacet[]>([]);
    const [directoryCapabilities, setDirectoryCapabilities] = useState<UserDirectoryCapabilities | null>(null);
    const [directoryTotal, setDirectoryTotal] = useState(0);
    const [directoryPage, setDirectoryPage] = useState(1);
    const [debouncedDirectoryQuery, setDebouncedDirectoryQuery] = useState('');
    const [isLoading, setIsLoading] = useState(true);
    const [loadErrorKey, setLoadErrorKey] = useState<string | null>(null);

    const isDirectoryMode = pageMode === 'directory';
    const rawFilters = useUsersPageFilters({
        accessUsers: users,
        directoryUsers,
    });
    const { setSearchTerm: rawSetSearchTerm, setRoleFilter: rawSetRoleFilter } = rawFilters;

    useEffect(() => {
        latestSearchTermRef.current = rawFilters.searchTerm;
    }, [rawFilters.searchTerm]);

    useEffect(() => {
        if (searchDebounceRef.current !== null) {
            clearTimeout(searchDebounceRef.current);
            searchDebounceRef.current = null;
        }
        const syncedQuery = latestSearchTermRef.current.trim().toLowerCase();
        if (debouncedDirectoryQueryRef.current !== syncedQuery) {
            debouncedDirectoryQueryRef.current = syncedQuery;
            setDebouncedDirectoryQuery(syncedQuery);
            setDirectoryPage(1);
        }
        return () => {
            if (searchDebounceRef.current !== null) {
                clearTimeout(searchDebounceRef.current);
                searchDebounceRef.current = null;
            }
        };
    }, [isDirectoryMode]);

    const setSearchTerm = useCallback((term: string) => {
        latestSearchTermRef.current = term;
        rawSetSearchTerm(term);
        if (searchDebounceRef.current !== null) {
            clearTimeout(searchDebounceRef.current);
            searchDebounceRef.current = null;
        }
        const nextQuery = term.trim().toLowerCase();
        if (!isDirectoryMode) {
            if (debouncedDirectoryQueryRef.current !== nextQuery) {
                debouncedDirectoryQueryRef.current = nextQuery;
                setDebouncedDirectoryQuery(nextQuery);
                setDirectoryPage(1);
            }
            return;
        }
        searchDebounceRef.current = setTimeout(() => {
            searchDebounceRef.current = null;
            if (debouncedDirectoryQueryRef.current === nextQuery) return;
            debouncedDirectoryQueryRef.current = nextQuery;
            setDebouncedDirectoryQuery(nextQuery);
            setDirectoryPage(1);
        }, 250);
    }, [isDirectoryMode, rawSetSearchTerm]);

    const setRoleFilter = useCallback((role: string) => {
        rawSetRoleFilter(role);
        if (isDirectoryMode) {
            setDirectoryPage(1);
        }
    }, [isDirectoryMode, rawSetRoleFilter]);

    const filters = useMemo(
        () => ({
            ...rawFilters,
            setSearchTerm,
            setRoleFilter,
        }),
        [rawFilters, setRoleFilter, setSearchTerm],
    );

    const resetDirectoryData = useCallback(() => {
        setDirectoryUsers([]);
        setDirectoryAvailableRoles([]);
        setDirectoryTotal(0);
    }, []);

    // Access mode already has the full authorized collection. Local filtering
    // must not refetch the list and its capabilities on every keystroke.
    const query = isDirectoryMode ? debouncedDirectoryQuery : '';
    const effectiveDirectoryPage = isDirectoryMode ? directoryPage : 1;
    const directoryRole = isDirectoryMode && rawFilters.roleFilter !== 'all' ? rawFilters.roleFilter : undefined;
    const fetchUsers = useCallback(async () => {
        request.current?.abort();
        const controller = new AbortController();
        request.current = controller;
        const owner = getSessionOwnershipSnapshot();
        const current = () => !controller.signal.aborted && isSessionOwnershipCurrent(owner);
        try {
            setIsLoading(true);
            setLoadErrorKey(null);
            if (pageMode === 'access' || pageMode === 'department-access') {
                const data = pageMode === 'access'
                    ? await accessApi.listAccessUsers(undefined, { signal: controller.signal })
                    : await accessApi.listDepartmentAccessUsers(departmentId);
                if (!current()) return;
                setUsers(data);
                resetDirectoryData();
                if (loadDirectoryCapabilities) {
                    try {
                        const directory = await userDirectoryApi.listDirectoryUsers({ skip: 0, limit: 1 }, { signal: controller.signal });
                        if (!current()) return;
                        setDirectoryCapabilities(directory.capabilities ?? null);
                        setDirectoryAvailableRoles(directory.available_roles ?? []);
                    } catch {
                        if (current()) { setDirectoryCapabilities(null); setDirectoryAvailableRoles([]); }
                    }
                } else setDirectoryCapabilities(null);
                return;
            }
            if (pageMode === 'directory') {
                const data = await userDirectoryApi.listDirectoryUsers({ q: query || undefined,
                    role_name: directoryRole,
                    skip: (effectiveDirectoryPage - 1) * DIRECTORY_PAGE_SIZE, limit: DIRECTORY_PAGE_SIZE,
                }, { signal: controller.signal });
                if (!current()) return;
                setUsers([]); setDirectoryUsers(data.items);
                setDirectoryAvailableRoles(data.available_roles ?? []);
                setDirectoryCapabilities(data.capabilities ?? null); setDirectoryTotal(data.total);
                return;
            }
            setUsers([]); resetDirectoryData(); setDirectoryCapabilities(null);
        } catch (error) {
            if (!current()) return;
            logError('Failed to fetch users.', error);
            // Retain committed rows separately from the reload warning.
            setLoadErrorKey(apiClient.toUiMessageKey(error));
        } finally {
            if (current()) setIsLoading(false);
        }
    }, [effectiveDirectoryPage, departmentId, directoryRole, query, loadDirectoryCapabilities, pageMode, resetDirectoryData]);

    const applyCommittedUser = useCallback((updated: AccessUserRead) => {
        request.current?.abort();
        setUsers((previous) => previous.map((user) => user.id === updated.id ? updated : user));
        setIsLoading(false);
    }, []);

    useEffect(() => {
        if (currentUserLoaded && pageMode !== 'forbidden') {
            void fetchUsers();
        }
        return () => request.current?.abort();
    }, [currentUserLoaded, fetchUsers, pageMode]);

    return {
        directoryAvailableRoles,
        directoryCapabilities,
        directoryPage,
        directoryTotal,
        directoryUsers,
        fetchUsers,
        applyCommittedUser,
        filters,
        isLoading,
        loadErrorKey,
        setDirectoryPage,
        users,
    };
}
