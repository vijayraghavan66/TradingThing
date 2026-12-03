import { clsx } from "clsx"

interface BadgeProps {
  variant?: "profit" | "loss" | "neutral" | "accent" | "warning"
  children: React.ReactNode
  className?: string
  dot?: boolean
}

export function Badge({ variant = "neutral", children, className, dot }: BadgeProps) {
  const map: Record<string, string> = {
    profit: "badge-profit",
    loss: "badge-loss",
    neutral: "badge-neutral",
    accent: "badge-accent",
    warning: "bg-[var(--warning)]/10 text-[var(--warning)] inline-flex items-center gap-1 px-2 py-0.5 text-xs font-medium rounded-full",
  }
  return (
    <span className={clsx(map[variant] || map.neutral, className)}>
      {dot && (
        <span className={clsx(
          "w-1.5 h-1.5 rounded-full",
          variant === "profit" && "bg-[var(--profit)]",
          variant === "loss" && "bg-[var(--loss)]",
          variant === "warning" && "bg-[var(--warning)]",
          variant === "accent" && "bg-[var(--accent)]"
        )} />
      )}
      {children}
    </span>
  )
}
