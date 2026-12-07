import type { ReactNode } from "react";

/** 一句提示。error 时用警示色，并让读屏软件立即读出。 */
export function Notice({ kind = "info", children }: { kind?: "info" | "error"; children: ReactNode }) {
  return (
    <div className={`notice notice-${kind}`} role={kind === "error" ? "alert" : "status"}>
      {children}
    </div>
  );
}
