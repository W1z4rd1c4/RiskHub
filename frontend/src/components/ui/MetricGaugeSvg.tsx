import { motion } from 'framer-motion';
import { useMotionTransition } from '@/lib/motion';
import { cn } from '@/lib/utils';

interface GaugeZone {
    startPct: number;
    endPct: number;
    className: string;
}

interface GaugeMarker {
    positionPct: number;
    className?: string;
    title?: string;
}

interface MetricGaugeSvgProps {
    valuePct: number;
    pointerClassName: string;
    className?: string;
    trackClassName?: string;
    zones?: GaugeZone[];
    markers?: GaugeMarker[];
}

function clampPercent(value: number): number {
    return Math.max(0, Math.min(100, value));
}

export function MetricGaugeSvg({
    valuePct,
    pointerClassName,
    className,
    trackClassName = 'fill-current text-tint/5',
    zones = [],
    markers = [],
}: MetricGaugeSvgProps) {
    const clampedValue = clampPercent(valuePct);
    // #191: the pointer glides to a new reading (`valueChange`); instant under reduced motion.
    const pointerTransition = useMotionTransition('valueChange');

    return (
        <svg viewBox="0 0 100 16" aria-hidden="true" className={cn('h-8 w-full overflow-visible', className)}>
            <rect x="0" y="7" width="100" height="2" rx="1" className={cn('fill-current', trackClassName)} />
            {zones.map((zone, index) => {
                const start = clampPercent(zone.startPct);
                const end = clampPercent(zone.endPct);
                const width = Math.max(0, end - start);
                return (
                    <rect
                        key={`${start}-${end}-${index}`}
                        x={start}
                        y="7"
                        width={width}
                        height="2"
                        rx="1"
                        className={cn('fill-current', zone.className)}
                    />
                );
            })}
            {markers.map((marker, index) => (
                <g key={`${marker.positionPct}-${index}`} className="fill-current">
                    {marker.title ? <title>{marker.title}</title> : null}
                    <line
                        x1={clampPercent(marker.positionPct)}
                        x2={clampPercent(marker.positionPct)}
                        y1="4"
                        y2="12"
                        className={cn('stroke-current', marker.className ?? 'text-tint/20')}
                        strokeWidth="0.75"
                    />
                </g>
            ))}
            <motion.circle
                initial={false}
                animate={{ cx: clampedValue }}
                cy="8"
                r="2.5"
                className={cn('fill-current stroke-background', pointerClassName)}
                strokeWidth="1.5"
                transition={pointerTransition}
            />
        </svg>
    );
}
