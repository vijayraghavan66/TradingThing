import type { Metadata } from 'next'
import './globals.css'
import { Providers } from '@/components/providers'

export const metadata: Metadata = {
  title: 'Paper Trading Platform',
  description: 'Local paper trading for NSE equities and Kraken spot markets',
  icons: { icon: 'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 32 32%22%3E%3Cpath fill=%22none%22 stroke=%22%23318168%22 stroke-width=%224%22 d=%22M3 25L12 15L19 20L29 6%22/%3E%3C/svg%3E' },
}

export default function RootLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body>
        <nav aria-label="Execution modes" className="px-4 py-2 text-sm">
          <a href="/">Paper · Virtual funds</a>{'  |  '}
          <a href="/execution/console#sandbox">Sandbox</a>{'  |  '}
          <a href="/execution/console#live">Live · Read only</a>
        </nav>
        <Providers>{children}</Providers>
      </body>
    </html>
  )
}
