import { Link } from 'react-router-dom';

import type { Authz } from '@/authz/policy';
import { cn } from '@/lib/utils';

export type RegisterAccess = Pick<Authz, 'can' | 'isPlatformAdmin'>;
type Register = 'assets' | 'processes' | 'vendors';

interface RelatedRegisterNameProps {
    access?: RegisterAccess;
    from: Register;
    resource: Register;
    recordId: number | null | undefined;
    /** Only names supplied on visible relationship rows may be links. */
    name: string | null | undefined;
    fallback?: string;
    rowKey: string;
    className?: string;
}

export function RelatedRegisterName({
    access, from, resource, recordId, name, fallback, rowKey, className,
}: RelatedRegisterNameProps) {
    if (!name?.trim()) return <span className={className}>{fallback}</span>;
    if (!recordId || recordId < 1 || !Number.isSafeInteger(recordId)
        || access?.isPlatformAdmin || !access?.can('read', resource)) {
        return <span className={className}>{name}</span>;
    }

    return (
        <span className={cn('min-w-0 break-words', className)} data-register-row={rowKey}>
            <Link
                data-row-detail=""
                to={`/${resource}/${recordId}`}
                state={{ relatedFrom: from }}
                className="rounded-sm font-medium text-accent-text underline underline-offset-4 focus-ring"
            >
                {name}
            </Link>
        </span>
    );
}
