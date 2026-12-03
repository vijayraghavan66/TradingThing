"use client"

import { forwardRef, InputHTMLAttributes } from "react"
import { clsx } from "clsx"

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {}

export const Input = forwardRef<HTMLInputElement, InputProps>(
  ({ className, ...props }, ref) => {
    return <input ref={ref} className={clsx("input", className)} {...props} />
  }
)
Input.displayName = "Input"
