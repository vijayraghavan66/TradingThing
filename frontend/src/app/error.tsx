'use client'

import { useEffect } from 'react'

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  useEffect(() => {
    console.error('Dashboard error boundary caught:', error)
  }, [error])

  return (
    <div className="min-h-screen flex items-center justify-center bg-[var(--bg)] p-8">
      <div className="max-w-md text-center space-y-4">
        <div className="w-12 h-12 mx-auto rounded-full bg-[var(--loss)]/10 flex items-center justify-center">
          <span className="text-[var(--loss)] text-lg font-bold">!</span>
        </div>
        <h2 className="text-lg font-semibold text-[var(--text-1)]">Something went wrong</h2>
        <p className="text-xs text-[var(--text-3)] font-mono break-all">
          {error.message || 'A rendering error occurred'}
        </p>
        <button
          onClick={() => reset()}
          className="px-4 py-2 text-sm font-medium bg-[var(--accent)] text-white rounded-md hover:opacity-90 transition-opacity"
        >
          Try again
        </button>
      </div>
    </div>
  )
}
