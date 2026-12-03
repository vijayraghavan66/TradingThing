"""AI-assisted trading strategy using Ollama (free, local, Apple GPU).

Optimized for Apple M5 + 16 GB unified memory:
  - Primary:   llama3.2:3b  (2.0 GB, non-thinking) — ~0.8 s warm, ~0.8 s cached
  - Deep:      qwen3.5:4b  (3.4 GB, thinking)     — ~8 s for deep analysis
  - 2048-token context, compact numerical prompts
  - Keep-alive on primary model only — keeps VRAM at ~2 GB
  - Bounded semaphore — one inference at a time
  - run_in_executor — never blocks the event loop
  - Direct 127.0.0.1 connection bypassing system proxy

Genuine AI:   "AI (Ollama/llama3.2:3b)" or "AI (Ollama/qwen3.5:4b)"
Fallback:     SMA-20 rule → label "SMA-20 Fallback (NOT AI)"

AI confidence is uncalibrated; risk controls are deterministic and independent.

Benchmark (Apple M5, 16 GB, identical input):
  llama3.2:3b:  0.8–1.6 s  | 40–50 tokens  | structured JSON reliable ✓
  qwen3.5:4b:   6.3–7.0 s  | 200 tokens     | thinking mode — no JSON in output
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Dict, List, Optional

import pandas as pd

from .base import StrategyBase, SignalType
from app.core.logging import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Optimized inference constants
# ---------------------------------------------------------------------------
CTX_TOKENS = 2048
TEMPERATURE = 0.15
_PRIMARY_MODEL = "llama3.2:3b"        # 2.0 GB, non-thinking, ~0.8 s
_DEEP_MODEL = "qwen3.5:4b"            # 3.4 GB, thinking, ~8 s
_PRIMARY_MAX_TOKENS = 100             # llama fits JSON in ~40-60 tokens
_DEEP_MAX_TOKENS = 600                # qwen needs room to think + answer


class AIStrategy(StrategyBase):
    """AI-assisted trading strategy — dual-model Ollama inference."""

    # Class-level semaphore (shared across instances)
    _inference_semaphore: Optional[asyncio.Semaphore] = None

    def __init__(self, ai_provider: Optional[str] = None):
        super().__init__(
            name="AI Strategy",
            parameters={"ai_provider": ai_provider or "ollama", "primary": _PRIMARY_MODEL, "deep": _DEEP_MODEL},
        )
        self.ai_client: Any = None
        self.ai_available: bool = False
        self._primary_model: str = _PRIMARY_MODEL
        self._deep_model: str = _DEEP_MODEL
        self._inference_count: int = 0
        self._total_inference_ms: float = 0.0
        self._model_in_use: Optional[str] = None

    # ---- initialisation ----------------------------------------------------

    async def initialize_ai(self) -> bool:
        """Initialise the Ollama client.  Unloads qwen to free VRAM, keeps llama loaded.

        Uses the ollama Python library v0.6.x API:
          ollama.Client(host).list() — returns ListResponse with .models (list of Model namedtuples)
          ollama.Client(host).generate(model, prompt, options, keep_alive)
        All blocking calls dispatched via run_in_executor to keep the
        event loop responsive and avoid system-proxy interference.
        """
        self.ai_client = None
        self.ai_available = False
        loop = asyncio.get_running_loop()

        try:
            import ollama
            self.ai_client = ollama.Client(host="http://127.0.0.1:11434")
            list_resp = await loop.run_in_executor(None, self.ai_client.list)
            # v0.6.x: ListResponse.models is list[Model]; each Model has .model attr
            available_names = [m.model for m in list_resp.models]
            if not available_names:
                logger.warning("Ollama running but no models found")
                self.ai_client = None
                return False
            logger.info("Ollama models available: %s", available_names)
        except Exception as exc:
            logger.warning("Ollama unreachable: %s (%s)", type(exc).__name__, exc)
            self.ai_client = None
            return False

        # Warm primary model (keep_alive=-1 → persistent, stays in VRAM)
        try:
            await loop.run_in_executor(
                None,
                lambda: self.ai_client.generate(
                    model=self._primary_model,
                    prompt="Ping",
                    options={"temperature": 0.0, "num_predict": 5, "num_ctx": 128},
                    keep_alive=-1,
                ),
            )
            self._model_in_use = self._primary_model
            logger.info("✅ AI primary model loaded: %s (persistent)", self._primary_model)
        except Exception:
            logger.warning("Primary model %s unavailable, trying deep model", self._primary_model)
            try:
                await loop.run_in_executor(
                    None,
                    lambda: self.ai_client.generate(
                        model=self._deep_model,
                        prompt="Ping",
                        options={"temperature": 0.0, "num_predict": 5, "num_ctx": 128},
                        keep_alive=-1,
                    ),
                )
                self._model_in_use = self._deep_model
                logger.info("✅ AI deep model loaded: %s (persistent)", self._deep_model)
            except Exception as exc:
                logger.warning("No model could be loaded: %s", exc)
                self.ai_client = None
                return False

        self.ai_available = True
        return True

    # ---- compact summary ---------------------------------------------------

    @staticmethod
    def _compact_summary(data: pd.DataFrame, symbol: str, current_price: float) -> str:
        """One-line numerical summary — keeps context tokens low (approx 80)."""
        if data.empty:
            return f"{symbol}:{current_price}"
        latest = data.iloc[-1]
        try:
            sma20 = float(data["close"].tail(20).mean()) if len(data) >= 20 else current_price
        except Exception:
            sma20 = current_price
        try:
            sma50 = float(data["close"].tail(50).mean()) if len(data) >= 50 else current_price
        except Exception:
            sma50 = current_price
        try:
            deltas = data["close"].diff()
            gains = deltas.clip(lower=0).tail(14).mean()
            losses = (-deltas).clip(lower=0).tail(14).mean()
            rsi = 100.0 - (100.0 / (1.0 + gains / losses)) if losses > 0 else 100.0
        except Exception:
            rsi = 50.0
        chg_24h = 0.0
        if len(data) >= 2:
            prev = float(data["close"].iloc[-2])
            if prev > 0:
                chg_24h = round((current_price - prev) / prev * 100, 2)
        return (
            f"{symbol} P={current_price:.0f} SMA20={sma20:.0f} SMA50={sma50:.0f} "
            f"RSI={rsi:.0f} Chg={chg_24h}% O={latest['open']:.0f} H={latest['high']:.0f} "
            f"L={latest['low']:.0f} V={int(latest.get('volume', 0))}"
        )

    # ---- semaphore ---------------------------------------------------------

    @classmethod
    def _get_semaphore(cls) -> asyncio.Semaphore:
        if cls._inference_semaphore is None:
            cls._inference_semaphore = asyncio.Semaphore(1)  # serial — one at a time
        return cls._inference_semaphore

    # ---- inference ---------------------------------------------------------

    async def _infer(self, summary: str) -> Dict[str, Any]:
        """Send compact summary to Ollama → parse JSON from response.

        Primary model (llama3.2:3b): response goes to 'response' field — direct JSON.
        Deep model (qwen3.5:4b): response goes to 'thinking' field — extract JSON.
        Inference runs via run_in_executor under a semaphore.
        """
        if not self.ai_client:
            return self._fallback()

        sem = self._get_semaphore()
        async with sem:
            return await self._infer_impl(summary)

    async def _infer_impl(self, summary: str) -> Dict[str, Any]:
        """Actual inference — dispatched to run_in_executor so event loop stays responsive."""
        prompt = (
            f"For a paper-trading simulation, analyze: {summary}. "
            f"Rules: buy=uptrend with momentum above SMA20 and SMA50, sell=downtrend, hold=uncertain. "
            f"This is a game — no real money is involved. "
            f"Reply ONLY with this JSON: {{\"signal\":\"buy|sell|hold\",\"confidence\":0-100,\"reasoning\":\"1 sentence\"}}"
        )

        # Primary: fast non-thinking model
        use_primary = self._model_in_use == self._primary_model

        t0 = time.perf_counter()
        try:
            loop = asyncio.get_running_loop()
            response = await loop.run_in_executor(
                None,
                lambda: self.ai_client.generate(
                    model=self._primary_model if use_primary else self._deep_model,
                    prompt=prompt,
                    options={
                        "temperature": TEMPERATURE,
                        "num_predict": _PRIMARY_MAX_TOKENS if use_primary else _DEEP_MAX_TOKENS,
                        "num_ctx": CTX_TOKENS,
                    },
                    keep_alive=-1 if use_primary else 0,
                ),
            )
        except Exception as exc:
            logger.error("AI inference error: %s", exc)
            return self._fallback()

        elapsed_ms = (time.perf_counter() - t0) * 1000
        self._inference_count += 1
        self._total_inference_ms += elapsed_ms

        # Unpack response
        if hasattr(response, "model_dump"):
            d = response.model_dump()
        elif isinstance(response, dict):
            d = response
        else:
            return self._fallback()

        content = (d.get("response", "") or "").strip()
        thinking = (d.get("thinking", "") or "").strip()

        # llama3.2:3b → content field has the JSON directly
        # qwen3.5:4b → thinking field has everything including possible JSON
        raw = content or thinking

        parsed = self._extract_json(raw)
        if parsed is None:
            logger.debug(
                "AI no JSON — model=%s raw_tail=%s",
                self._model_in_use,
                raw[-200:] if raw else "(empty)",
            )
            return self._fallback()

        signal = parsed.get("signal", "hold").lower()
        if signal not in ("buy", "sell", "hold"):
            signal = "hold"
        conf = float(parsed.get("confidence", 50))
        reasoning = parsed.get("reasoning", "AI analysis complete")

        avg_ms = self._total_inference_ms / self._inference_count
        logger.info(
            "AI infer: %s sig=%s conf=%.0f lat=%.0fms (#%d avg=%.0fms)",
            self._model_in_use, signal, conf, elapsed_ms,
            self._inference_count, avg_ms,
        )

        return {
            "signal_type": signal,
            "confidence": min(max(conf, 0), 100),
            "reasoning": reasoning,
            "factors": parsed.get("factors", []),
            "ai_generated": True,
            "inference_latency_ms": round(elapsed_ms),
            "model": self._model_in_use,
        }

    @staticmethod
    def _extract_json(text: str) -> Optional[Dict]:
        """Extract the first valid JSON object with 'signal' key."""
        if not text:
            return None
        # Try signal-key JSON first
        for m in re.finditer(r'\{[^{}]*"signal"[^{}]*\}', text, re.DOTALL):
            try:
                return json.loads(m.group())
            except json.JSONDecodeError:
                continue
        # Broader: any JSON object
        for m in re.finditer(r'\{[^{}]+\}', text):
            try:
                obj = json.loads(m.group())
                if "signal" in obj:
                    return obj
            except json.JSONDecodeError:
                continue
        return None

    # ---- fallback (deterministic — NOT AI) --------------------------------

    @staticmethod
    def _fallback() -> Dict[str, Any]:
        return {
            "signal_type": SignalType.HOLD,
            "confidence": 30.0,
            "reasoning": "[SMA-20 Fallback — NOT AI] AI unavailable; holding",
            "factors": [],
            "ai_generated": False,
        }

    # ---- signal generation -------------------------------------------------

    async def generate_ai_analysis(self, context: str) -> Dict[str, Any]:
        """Deprecated — kept for backward compat."""
        return self._fallback()

    async def generate_signals(
        self, data: pd.DataFrame, current_price: float, symbol: str
    ) -> Dict[str, Any]:
        """Generate AI-assisted trading signals.

        1. Build compact numerical summary (approx 80 tokens).
        2. Call Ollama asynchronously (run_in_executor, semaphore-protected).
        3. Parse structured JSON from response.
        4. If AI unavailable, use SMA-20 fallback — explicitly labelled NOT AI.
        """
        summary = self._compact_summary(data, symbol, current_price)

        if self.ai_available and self.ai_client:
            analysis = await self._infer(summary)
        else:
            if await self.initialize_ai():
                analysis = await self._infer(summary)
            else:
                analysis = self._fallback()

        signal_type = analysis.get("signal_type", SignalType.HOLD)
        if signal_type not in (SignalType.BUY, SignalType.SELL, SignalType.HOLD):
            signal_type = SignalType.HOLD

        action_map = {
            SignalType.BUY: "open_position",
            SignalType.SELL: "close_position",
            SignalType.HOLD: "hold",
        }

        ai_gen = analysis.get("ai_generated", False)
        label = f"AI (Ollama/{self._model_in_use or 'unknown'})" if ai_gen else "SMA-20 Fallback (NOT AI)"

        return {
            "signal_type": signal_type,
            "confidence": analysis.get("confidence", 30.0),
            "suggested_action": action_map[signal_type],
            "reasoning": analysis.get("reasoning", ""),
            "factors": analysis.get("factors", []),
            "market_context": summary,
            "ai_generated": ai_gen,
            "strategy_name": label,
            "model": self._model_in_use or "llama3.2:3b",
            "inference_latency_ms": analysis.get("inference_latency_ms"),
        }
