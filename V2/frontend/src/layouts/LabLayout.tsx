import type { ReactNode } from 'react'
import { Activity, Cpu, FileText, Home, Microscope } from 'lucide-react'
import type { HealthResponse } from '../types/api'

export type AppView = 'dashboard' | 'confirm' | 'lab' | 'report'

interface LabLayoutProps {
  currentView: AppView
  hasSession: boolean
  isConfirmed: boolean
  health: HealthResponse | null
  healthError: string | null
  onNavigate: (view: AppView) => void
  children: ReactNode
}

export function LabLayout({
  currentView,
  hasSession,
  isConfirmed,
  health,
  healthError,
  onNavigate,
  children,
}: LabLayoutProps) {
  return (
    <div className="min-h-screen flex flex-col bg-bg text-text">
      <header className="border-b border-border bg-surface no-print">
        <div className="max-w-[1280px] mx-auto px-6 py-3 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-8 h-8 border border-primary bg-primary/10 flex items-center justify-center rounded-sm">
              <Cpu className="w-4 h-4 text-primary" aria-hidden="true" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="font-semibold tracking-tight text-text">
                  Circuit Doc Bench
                </span>
                <span className="font-display text-xs text-primary uppercase">
                  V2
                </span>
              </div>
              <p className="text-xs text-text-muted">
                Don&apos;t just complete the experiment. Understand why it works.
              </p>
            </div>
          </div>

          <nav aria-label="Primary navigation" className="flex flex-wrap items-center gap-1.5 sm:gap-2">
            <button
              type="button"
              onClick={() => onNavigate('dashboard')}
              className={`inline-flex items-center gap-1.5 whitespace-nowrap px-2.5 py-1.5 text-xs sm:px-3 sm:text-sm border rounded-sm ${
                currentView === 'dashboard'
                  ? 'border-primary bg-primary/10 text-primary'
                  : 'border-border text-text-muted hover:text-text hover:bg-surface-raised'
              }`}
            >
              <Home className="w-3.5 h-3.5 sm:w-4 sm:h-4 shrink-0" aria-hidden="true" />
              Dashboard
            </button>

            {hasSession && !isConfirmed && (
              <button
                type="button"
                onClick={() => onNavigate('confirm')}
                className={`inline-flex items-center gap-1.5 whitespace-nowrap px-2.5 py-1.5 text-xs sm:px-3 sm:text-sm border rounded-sm ${
                  currentView === 'confirm'
                    ? 'border-warning bg-warning/10 text-warning'
                    : 'border-border text-text-muted hover:text-text hover:bg-surface-raised'
                }`}
              >
                Confirm Circuit
              </button>
            )}

            {hasSession && isConfirmed && (
              <button
                type="button"
                onClick={() => onNavigate('lab')}
                className={`inline-flex items-center gap-1.5 whitespace-nowrap px-2.5 py-1.5 text-xs sm:px-3 sm:text-sm border rounded-sm ${
                  currentView === 'lab'
                    ? 'border-info bg-info/10 text-info'
                    : 'border-border text-text-muted hover:text-text hover:bg-surface-raised'
                }`}
              >
                <Microscope className="w-3.5 h-3.5 sm:w-4 sm:h-4 shrink-0" aria-hidden="true" />
                Diagnostic Lab
              </button>
            )}

            {hasSession && (
              <button
                type="button"
                onClick={() => onNavigate('report')}
                className={`inline-flex items-center gap-1.5 whitespace-nowrap px-2.5 py-1.5 text-xs sm:px-3 sm:text-sm border rounded-sm ${
                  currentView === 'report'
                    ? 'border-primary bg-primary/10 text-primary'
                    : 'border-border text-text-muted hover:text-text hover:bg-surface-raised'
                }`}
              >
                <FileText className="w-3.5 h-3.5 sm:w-4 sm:h-4 shrink-0" aria-hidden="true" />
                Report
              </button>
            )}
          </nav>

          <div className="flex items-center gap-2 text-xs font-mono">
            <Activity
              className={`w-3.5 h-3.5 ${
                health ? 'text-primary' : healthError ? 'text-danger' : 'text-warning'
              }`}
              aria-hidden="true"
            />
            {health ? (
              <span className="text-primary">
                API: ONLINE ({health.session_store})
              </span>
            ) : healthError ? (
              <span className="text-danger">API: OFFLINE</span>
            ) : (
              <span className="text-warning">API: CHECKING</span>
            )}
          </div>
        </div>
      </header>

      <main className="flex-1 max-w-[1280px] w-full mx-auto px-6 py-6">
        {children}
      </main>
    </div>
  )
}
