import { clsx } from "clsx"
import { HTMLAttributes } from "react"

interface CardProps extends HTMLAttributes<HTMLDivElement> {
  variant?: "default" | "flat"
}
export function Card({ variant = "default", className, children, ...props }: CardProps) {
  return (
    <div
      className={clsx(
        variant === "default" && "bg-[var(--surface-1)] border border-[var(--border-1)] rounded-lg",
        variant === "flat" && "bg-transparent",
        className
      )}
      {...props}
    >
      {children}
    </div>
  )
}

interface CardHeaderProps extends HTMLAttributes<HTMLDivElement> {}
export function CardHeader({ className, children, ...props }: CardHeaderProps) {
  return <div className={clsx("px-4 py-3 border-b border-[var(--border-1)] flex items-center justify-between", className)} {...props}>{children}</div>
}

interface CardContentProps extends HTMLAttributes<HTMLDivElement> {}
export function CardContent({ className, children, ...props }: CardContentProps) {
  return <div className={clsx("p-4", className)} {...props}>{children}</div>
}
