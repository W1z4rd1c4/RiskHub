export const usersKeys = {
    download: (account: number, key: string) => ['users', account, 'download', key] as const,
    review: (account: number, plan: string) => ['users', account, 'change-review', plan] as const,
    applications: (account: number) => ['users', account, 'applications'] as const,
    accessDepartmentManagers: (departmentId: number | undefined) => (
        ['users', 'access', 'department-managers', departmentId] as const
    ),
};
