"use client"

import { useEffect, useRef } from 'react'
import { createChart, ColorType, IChartApi } from 'lightweight-charts'
import { getPnLChart } from '@/lib/api'

export default function PnLChart() {
  const chartContainerRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)

  useEffect(() => {
    if (!chartContainerRef.current) return

    // Create chart
    const chart = createChart(chartContainerRef.current, {
      width: chartContainerRef.current.clientWidth,
      height: 300,
      layout: {
        background: { type: ColorType.Solid, color: '#0f172a' },
        textColor: '#94a3b8',
      },
      grid: {
        vertLines: { color: '#1e293b' },
        horzLines: { color: '#1e293b' },
      },
      rightPriceScale: {
        borderColor: '#334155',
      },
      timeScale: {
        borderColor: '#334155',
      },
    })

    chartRef.current = chart

    // Add line series
    const lineSeries = chart.addLineSeries({
      color: '#0ea5e9',
      lineWidth: 2,
    })

    // Fetch and set data
    const fetchData = async () => {
      try {
        const data = await getPnLChart(30)
        if (data.equity_curve && data.equity_curve.length > 0) {
          const chartData = data.equity_curve.map((point: any) => ({
            time: new Date(point.timestamp).getTime() / 1000,
            value: point.cumulative_pnl,
          }))
          lineSeries.setData(chartData)
        }
      } catch (error) {
        console.error('Failed to fetch P&L chart data:', error)
      }
    }

    fetchData()

    // Handle resize
    const handleResize = () => {
      if (chartContainerRef.current) {
        chart.applyOptions({
          width: chartContainerRef.current.clientWidth,
        })
      }
    }

    window.addEventListener('resize', handleResize)

    return () => {
      window.removeEventListener('resize', handleResize)
      chart.remove()
    }
  }, [])

  return (
    <div className="bg-dark-900 rounded-lg border border-dark-800 p-4">
      <h3 className="text-lg font-semibold text-white mb-4">P&L Trend (30 Days)</h3>
      <div ref={chartContainerRef} className="w-full" />
    </div>
  )
}
