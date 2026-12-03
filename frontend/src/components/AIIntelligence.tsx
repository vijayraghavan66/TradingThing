"use client"

import { useState, useEffect, useCallback } from "react"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { StatusDot } from "@/components/ui/status-dot"
import { analyzeStrategy } from "@/lib/api"
import { Brain, Clock, Zap } from "lucide-react"
import { clsx } from "clsx"

const WATCHLIST = ["RELIANCE.NS","TATASTEEL.NS","INFY.NS","HDFCBANK.NS"]

interface Signal {
  symbol: string
  signal: string
  confidence: number
  ai_generated: boolean
  reasoning?: string
  latency_ms?: number
  error?: string
  model?: string
  timestamp?: string
}

export default function AIIntelligence() {
  const [signals, setSignals] = useState<Signal[]>([])
  const [loading, setLoading] = useState(false)
  const [ollamaAvailable, setOllamaAvailable] = useState<boolean | null>(null)
  const [latency, setLatency] = useState<number | null>(null)

  const runAnalysis = useCallback(async (symbol: string) => {
    try {
      const res = await analyzeStrategy("ai", symbol, "1mo")
      return {
        symbol,
        signal: res.signal || "hold",
        confidence: res.confidence || 50,
        ai_generated: res.ai_generated || false,
        reasoning: res.reasoning || "",
        latency_ms: res.latency_ms,
        model: res.model,
        error: res.error,
      }
    } catch (e: any) {
      return { symbol, signal: "error", confidence: 0, ai_generated: false, error: e.message }
    }
  }, [])

  const scanAll = useCallback(async () => {
    setLoading(true)
    const start = Date.now()
    const results: Signal[] = []
    let aiDetected = false
    for (const sym of WATCHLIST) {
      const s = await runAnalysis(sym)
      results.push({ ...s, timestamp: new Date().toISOString() })
      if (s.ai_generated) aiDetected = true
    }
    setSignals(results)
    setLatency(Date.now() - start)
    setOllamaAvailable(aiDetected)
    setLoading(false)
  }, [runAnalysis])

  useEffect(() => { scanAll() }, [])

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <div>
            <h2 className="text-sm font-semibold flex items-center gap-2">
              <Brain size={16} /> AI Intelligence
            </h2>
            <p className="text-xs text-[var(--text-3)] mt-0.5">llama3.2:3b — local inference</p>
          </div>
          <div className="flex items-center gap-3">
            {ollamaAvailable !== null && (
              <StatusDot status={ollamaAvailable ? "ok" : "err"} />
            )}
            <span className="text-xs text-[var(--text-3)]">
              {ollamaAvailable === true ? "AI ready" : ollamaAvailable === false ? "Fallback mode" : "Checking..."}
            </span>
          </div>
        </CardHeader>
        <CardContent>
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2 text-xs text-[var(--text-3)]">
              <Zap size={12} />
              <span>{latency != null ? `Scan completed in ${(latency/1000).toFixed(1)}s` : ""}</span>
            </div>
            <Button variant="secondary" size="sm" onClick={scanAll} disabled={loading}>
              {loading ? "Scanning..." : "Re-scan"}
            </Button>
          </div>

          {/* Activity Timeline */}
          <div className="space-y-3 max-h-[500px] overflow-auto">
            {signals.length === 0 && !loading && (
              <p className="text-sm text-[var(--text-3)] text-center py-6">No AI analysis yet. Click Re-scan to begin.</p>
            )}

            {signals.map((sig, i) => (
              <div key={i} className={clsx(
                "p-3 rounded-lg border text-sm",
                sig.signal === "buy" ? "border-[var(--profit)]/20 bg-[var(--profit)]/5" :
                sig.signal === "sell" ? "border-[var(--loss)]/20 bg-[var(--loss)]/5" :
                "border-[var(--border-1)] bg-[var(--surface-2)]"
              )}>
                <div className="flex items-center justify-between mb-1">
                  <div className="flex items-center gap-2">
                    <span className="font-medium">{sig.symbol.replace(".NS","")}</span>
                    <Badge
                      variant={sig.signal === "buy" ? "profit" : sig.signal === "sell" ? "loss" : "neutral"}
                      dot
                    >
                      {sig.signal.toUpperCase()}
                    </Badge>
                    <Badge variant={sig.ai_generated ? "accent" : "neutral"}>
                      {sig.ai_generated ? sig.model || "AI (Ollama)" : "SMA-20 Fallback (NOT AI)"}
                    </Badge>
                  </div>
                  <div className="flex items-center gap-2 text-xs text-[var(--text-3)]">
                    {sig.latency_ms != null && (
                      <span className="flex items-center gap-1"><Clock size={10} /> {sig.latency_ms}ms</span>
                    )}
                    <span className="font-mono tabular-nums">{sig.confidence.toFixed(0)}%</span>
                  </div>
                </div>
                {sig.reasoning && (
                  <p className="text-xs text-[var(--text-2)] mt-1 line-clamp-3">{sig.reasoning}</p>
                )}
                {sig.error && <p className="text-xs text-[var(--loss)] mt-1">{sig.error}</p>}
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
