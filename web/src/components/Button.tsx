import type { ButtonHTMLAttributes } from "react";

type Props = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "danger" | "ghost";
  block?: boolean;
  /** 请求进行中：不可点，显示 loadingText。 */
  loading?: boolean;
  loadingText?: string;
};

export function Button({ variant = "primary", block, loading, loadingText, disabled, className, children, type, ...rest }: Props) {
  const cls = ["btn", `btn-${variant}`, block ? "btn-block" : "", className ?? ""].filter(Boolean).join(" ");
  return (
    <button type={type ?? "button"} className={cls} disabled={disabled || loading} aria-busy={loading || undefined} {...rest}>
      {loading && loadingText ? loadingText : children}
    </button>
  );
}
