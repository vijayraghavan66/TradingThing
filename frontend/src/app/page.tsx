'use client'

import Dashboard from '@/components/Dashboard'
import { PortfolioProvider } from '@/contexts/PortfolioContext'

export default function Home() {
  return (
    <PortfolioProvider>
      <Dashboard />
    </PortfolioProvider>
  )
}
