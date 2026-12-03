import { clsx } from "clsx"

type Status = "ok" | "warn" | "err" | "off"

export function StatusDot({ status = "off", pulse = false }: { status?: Status; pulse?: boolean }) {
  return (
    <span
      className={clsx(
        "status-dot",
        status === "ok" && "status-dot-ok",
        status === "warn" && "status-dot-warn",
        status === "err" && "status-dot-err",
        status === "off" && "status-dot-off",
        pulse && "pulse-dot"
      )}
    />
  )
}
