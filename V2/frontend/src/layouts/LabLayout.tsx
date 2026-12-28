import type { ReactNode } from 'react'
import { Cpu, FileText, Home, Microscope } from 'lucide-react'

export type AppView = 'dashboard' | 'confirm' | 'lab' | 'report'

interface LabLayoutProps {
  currentView: AppView
  hasSession: boolean
  isConfirmed: boolean
  onNavigate: (view: AppView) => void
  children: ReactNode
}

export function LabLayout({
  currentView,
  hasSession,
  isConfirmed,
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
                  Circuit Doc
                </span>
                <span className="font-display text-xs text-primary uppercase">
                  V2
                </span>
              </div>
              <p className="text-xs sm:text-sm font-medium text-text">
                Circuit Trouble? Call Circuit Doc.
              </p>
              <p className="text-xs text-text-muted">
                Your intelligent companion for understanding, diagnosing and solving technical problems.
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
                Review circuit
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
                Workbench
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

        </div>
      </header>

      <main className="flex-1 max-w-[1280px] w-full mx-auto px-6 py-6">
        {children}
      </main>
    </div>
  )
}
