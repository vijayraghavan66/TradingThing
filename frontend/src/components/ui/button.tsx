"use client"
import { forwardRef, ButtonHTMLAttributes } from "react"
import { clsx } from "clsx"

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "danger" | "ghost" | "icon"
  size?: "sm" | "md"
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ variant = "secondary", size = "md", className, ...props }, ref) => {
    return (
      <button
        ref={ref}
        className={clsx(
          "btn",
          variant === "primary" && "btn-primary",
          variant === "secondary" && "btn-secondary",
          variant === "danger" && "btn-danger",
          variant === "ghost" && "btn-ghost",
          variant === "icon" && "btn-icon",
          size === "sm" && "btn-sm",
          className
        )}
        {...props}
      />
    )
  }
)
Button.displayName = "Button"
