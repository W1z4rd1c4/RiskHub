import { Crown, Server, UserCheck, Users } from 'lucide-react';

import { useTranslation } from '@/i18n/hooks';
import type { AccessUserRead } from '@/types/access';
import { Card } from '@/components/ui/card';

interface UsersAccessStatsProps {
    activeCount: number;
    isPlatformAdmin: boolean;
    privilegedCount: number;
    totalCount: number;
    users: AccessUserRead[];
}

export function UsersAccessStats({
    activeCount,
    isPlatformAdmin,
    privilegedCount,
    totalCount,
    users,
}: UsersAccessStatsProps) {
    const { t } = useTranslation('admin');
    const accessStatsGridClass = isPlatformAdmin ? 'md:grid-cols-4' : 'md:grid-cols-3';

    return (
        <div className={`grid grid-cols-1 ${accessStatsGridClass} gap-4`}>
            <Card padding="compact" className="flex items-center gap-4">
                <div className="bg-chart-2/20 p-3 rounded-xl">
                    <Users className="h-6 w-6 text-chart-2" />
                </div>
                <div>
                    <p className="text-sm text-muted-foreground">{t('access.stats.total_users')}</p>
                    <p className="text-2xl font-bold text-foreground">{totalCount}</p>
                </div>
            </Card>
            <Card padding="compact" className="flex items-center gap-4">
                <div className="bg-success/20 p-3 rounded-xl">
                    <UserCheck className="h-6 w-6 text-success-text" />
                </div>
                <div>
                    <p className="text-sm text-muted-foreground">{t('access.stats.active')}</p>
                    <p className="text-2xl font-bold text-foreground">{activeCount}</p>
                </div>
            </Card>
            <Card padding="compact" className="flex items-center gap-4">
                <div className="bg-warning/20 p-3 rounded-xl">
                    <Crown className="h-6 w-6 text-warning-text" />
                </div>
                <div>
                    <p className="text-sm text-muted-foreground">{t('access.stats.privileged')}</p>
                    <p className="text-2xl font-bold text-foreground">{privilegedCount}</p>
                </div>
            </Card>
            {isPlatformAdmin && (
                <Card padding="compact" className="flex items-center gap-4">
                    <div className="bg-muted-foreground/20 p-3 rounded-xl">
                        <Server className="h-6 w-6 text-muted-foreground" />
                    </div>
                    <div>
                        <p className="text-sm text-muted-foreground">{t('access.stats.sys_admins')}</p>
                        <p className="text-2xl font-bold text-foreground">{users.filter((user) => user.role.name === 'admin').length}</p>
                    </div>
                </Card>
            )}
        </div>
    );
}
