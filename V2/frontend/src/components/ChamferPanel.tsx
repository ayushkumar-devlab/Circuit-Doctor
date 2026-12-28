import type { ReactNode } from 'react'

interface ChamferPanelProps {
  label?: string
  rightSlot?: ReactNode
  children: ReactNode
  className?: string
  accentBorder?: 'default' | 'primary' | 'info' | 'warning' | 'danger'
}

const BORDER_COLOR: Record<NonNullable<ChamferPanelProps['accentBorder']>, string> = {
  default: 'border-border',
  primary: 'border-primary/40',
  info: 'border-info/40',
  warning: 'border-warning/50',
  danger: 'border-danger/50',
}

export function ChamferPanel({
  label,
  rightSlot,
  children,
  className = '',
  accentBorder = 'default',
}: ChamferPanelProps) {
  return (
    <section
      className={`rounded-xl border ${BORDER_COLOR[accentBorder]} bg-surface p-5 sm:p-6 transition-colors duration-200 print-surface ${className}`}
    >
      {(label || rightSlot) && (
        <header className="flex items-center justify-between gap-2 mb-3 pb-2.5 border-b border-border">
          {label ? (
            <h2 className="font-mono text-[11px] font-semibold uppercase tracking-widest text-text-muted">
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
  )
}
