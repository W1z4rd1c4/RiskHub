import { renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { ReactNode } from 'react';

import { useDepartmentRegisterScope } from '@/pages/departments/useDepartmentRegisterScope';
import { DepartmentRegisterScopeProvider } from '@/pages/departments/DepartmentRegisterScope';

function wrapper({ children }: { children: ReactNode }) {
    return (
        <DepartmentRegisterScopeProvider value={{ departmentId: 7, departmentName: 'Compliance' }}>
            {children}
        </DepartmentRegisterScopeProvider>
    );
}

describe('DepartmentRegisterScope', () => {
    it('provides the locked department to embedded registers', () => {
        const { result } = renderHook(useDepartmentRegisterScope, { wrapper });
        expect(result.current).toEqual({ departmentId: 7, departmentName: 'Compliance' });
    });

    it('leaves top-level registers unscoped', () => {
        const { result } = renderHook(useDepartmentRegisterScope);
        expect(result.current).toBeNull();
    });
});
