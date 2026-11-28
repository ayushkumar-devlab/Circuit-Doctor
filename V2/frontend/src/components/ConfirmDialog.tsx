import { AlertTriangle } from 'lucide-react'

interface ConfirmDialogProps {
  open: boolean
  title: string
  description: string
  confirmLabel?: string
  cancelLabel?: string
  busy?: boolean
  onConfirm: () => void
  onCancel: () => void
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  if (!open) return null

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-dialog-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-bg/80 p-4"
    >
      <div className="chamfer bg-border p-px w-full max-w-md">
        <div className="chamfer bg-surface p-5 space-y-4">
          <div className="flex items-start gap-3">
            <AlertTriangle
              className="w-5 h-5 text-warning shrink-0 mt-0.5"
              aria-hidden="true"
            />
            <div className="space-y-1">
              <h3
                id="confirm-dialog-title"
                className="text-base font-semibold text-text"
              >
                {title}
              </h3>
              <p className="text-sm text-text-muted">{description}</p>
            </div>
          </div>

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-border">
            <button
              type="button"
              disabled={busy}
              onClick={onCancel}
              className="px-3 py-1.5 text-sm border border-border text-text hover:bg-surface-raised rounded-sm disabled:opacity-50"
            >
              {cancelLabel}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={onConfirm}
              className="chamfer px-4 py-1.5 text-sm font-semibold bg-primary text-bg hover:opacity-90 disabled:opacity-50"
            >
              {busy ? 'Processing...' : confirmLabel}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
