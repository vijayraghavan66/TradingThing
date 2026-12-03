"use client"
import * as TooltipPrimitive from "@radix-ui/react-tooltip"
import { clsx } from "clsx"

export function TooltipProvider({ children }: { children: React.ReactNode }) {
  return <TooltipPrimitive.Provider delayDuration={200}>{children}</TooltipPrimitive.Provider>
}
export function Tooltip({ content, children }: { content: string; children: React.ReactNode }) {
  return (
    <TooltipPrimitive.Root>
      <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content
          sideOffset={4}
          className="z-50 px-2.5 py-1.5 text-xs rounded-md bg-[var(--neutral-800)] text-white shadow-md animate-fade-in"
        >
          {content}
          <TooltipPrimitive.Arrow className="fill-[var(--neutral-800)]" />
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  )
}
