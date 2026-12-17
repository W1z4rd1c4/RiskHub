export const usersKeys = {
    applications: (account: number) => ['users', account, 'applications'] as const,
    accessDepartmentManagers: (departmentId: number | undefined) => (
        ['users', 'access', 'department-managers', departmentId] as const
    ),
};
