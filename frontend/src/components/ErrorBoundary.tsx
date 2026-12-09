import { Component, type ErrorInfo, type ReactNode } from 'react'
import { AlertTriangle } from 'lucide-react'

interface State {
  failed: boolean
}

/** A rendering bug in one page shows a recoverable message instead of a blank screen; no stack is shown. */
export class ErrorBoundary extends Component<{ children: ReactNode; resetKey?: string }, State> {
  state: State = { failed: false }

  static getDerivedStateFromError(): State {
    return { failed: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('UI error', error.name, info.componentStack?.split('\n')[1]?.trim())
  }

  componentDidUpdate(prev: { resetKey?: string }): void {
    if (prev.resetKey !== this.props.resetKey && this.state.failed) this.setState({ failed: false })
  }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <div role="alert" className="mx-auto mt-16 max-w-md rounded-lg border border-red-200 bg-white p-6 text-center shadow-sm">
        <AlertTriangle className="mx-auto h-6 w-6 text-red-500" aria-hidden />
        <h2 className="mt-2 text-sm font-semibold text-slate-800">This page could not be displayed</h2>
        <p className="mt-1 text-sm text-slate-600">Reload the page or open another section. Your data is unchanged.</p>
        <button
          type="button"
          className="mt-4 rounded-md border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50"
          onClick={() => this.setState({ failed: false })}
        >
          Try again
        </button>
      </div>
    )
  }
}
