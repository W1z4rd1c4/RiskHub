import { createContext, useContext } from 'react';

export interface DepartmentRegisterScope {
    departmentId: number;
    departmentName: string;
}

export const DepartmentRegisterScopeContext = createContext<DepartmentRegisterScope | null>(null);

export function useDepartmentRegisterScope(): DepartmentRegisterScope | null {
    return useContext(DepartmentRegisterScopeContext);
}
