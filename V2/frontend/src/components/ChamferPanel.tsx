import type { ReactNode } from 'react'

interface ChamferPanelProps {
  label?: string
  rightSlot?: ReactNode
  children: ReactNode
  className?: string
  accentBorder?: 'default' | 'primary' | 'info' | 'warning' | 'danger'
}

const BORDER_COLOR: Record<NonNullable<ChamferPanelProps['accentBorder']>, string> = {
  default: 'bg-border',
  primary: 'bg-primary',
  info: 'bg-info',
  warning: 'bg-warning',
  danger: 'bg-danger',
}

export function ChamferPanel({
  label,
  rightSlot,
  children,
  className = '',
  accentBorder = 'default',
}: ChamferPanelProps) {
  return (
    <div className={`chamfer p-px ${BORDER_COLOR[accentBorder]} ${className}`}>
      <section className="chamfer bg-surface p-4 h-full print-surface">
        {(label || rightSlot) && (
          <header className="flex items-center justify-between gap-2 mb-3 pb-2 border-b border-border">
            {label ? (
              <h2 className="font-display text-xs uppercase tracking-wider text-text-muted">
                {label}
              </h2>
            ) : (
              <span />
            )}
            {rightSlot && <div className="flex items-center gap-2">{rightSlot}</div>}
          </header>
        )}
        {children}
      </section>
    </div>
  )
}
