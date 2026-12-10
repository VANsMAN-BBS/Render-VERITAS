import type { ReactNode } from "react";
import { useI18n } from "../i18n";

export function Button({
  children,
  variant = "primary",
  type = "button",
  disabled,
  onClick,
  className = "",
  title,
}: {
  children: ReactNode;
  variant?: "primary" | "secondary" | "danger" | "ghost";
  type?: "button" | "submit";
  disabled?: boolean;
  onClick?: () => void;
  className?: string;
  title?: string;
}) {
  return (
    <button
      type={type}
      className={`ta-button ta-button-${variant} ${className}`}
      disabled={disabled}
      onClick={onClick}
      title={title}
    >
      {children}
    </button>
  );
}

export function Card({
  title,
  actions,
  children,
  className = "",
}: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`ta-card ${className}`}>
      {title || actions ? (
        <header className="ta-card-header">
          <h2>{title}</h2>
          <div className="ta-card-actions">{actions}</div>
        </header>
      ) : null}
      <div className="ta-card-body">{children}</div>
    </section>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="ta-page-header">
      <div>
        <h1>{title}</h1>
        {subtitle ? <p>{subtitle}</p> : null}
      </div>
      {actions ? <div className="ta-page-actions">{actions}</div> : null}
    </header>
  );
}

export function StatusBadge({ value }: { value?: string | null }) {
  const normalized = (value || "UNKNOWN").toUpperCase();
  const tone =
    normalized === "PARTIALLY_COMPLETED" || normalized === "CANCEL_REQUESTED"
      ? "warning"
      : normalized.includes("COMPLETE") || normalized.includes("SUCCEEDED") || normalized === "EXTRACTED"
        ? "success"
        : normalized.includes("FAILED") || normalized.includes("CANCELLED") || normalized.includes("ERROR")
          ? "danger"
          : normalized.includes("RUNNING") || normalized.includes("QUEUED") || normalized.includes("RETRY")
            ? "warning"
            : "neutral";
  return <span className={`ta-badge ta-badge-${tone}`}>{value || "—"}</span>;
}

export function Badge({
  children,
  tone = "neutral",
}: {
  children: ReactNode;
  tone?: "neutral" | "success" | "warning" | "danger" | "accent";
}) {
  return <span className={`ta-badge ta-badge-${tone}`}>{children}</span>;
}

export function Loading({ label }: { label?: string }) {
  const { t } = useI18n();
  return <div className="ta-loading">{label || t("common.loading")}</div>;
}

export function EmptyState({
  title,
  hint,
  action,
}: {
  title: string;
  hint?: string;
  action?: ReactNode;
}) {
  return (
    <div className="ta-empty">
      <strong>{title}</strong>
      {hint ? <p>{hint}</p> : null}
      {action ? <div>{action}</div> : null}
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message?: string;
  onRetry?: () => void;
}) {
  const { t } = useI18n();
  return (
    <div className="ta-error">
      <strong>{t("common.error")}</strong>
      <p>{message || t("error.generic")}</p>
      {onRetry ? <Button variant="secondary" onClick={onRetry}>{t("common.retry")}</Button> : null}
    </div>
  );
}

export function Field({
  label,
  hint,
  required,
  children,
  className = "",
}: {
  label: string;
  hint?: string;
  required?: boolean;
  children: ReactNode;
  className?: string;
}) {
  return (
    <label className={`ta-field ${className}`}>
      <span className="ta-field-label">
        {label}
        {required ? <span className="ta-required">*</span> : null}
      </span>
      {children}
      {hint ? <small>{hint}</small> : null}
    </label>
  );
}

export function ProgressBar({ value }: { value: number }) {
  const percent = Math.max(0, Math.min(100, Math.round(value)));
  return (
    <div className="ta-progress" aria-label={`${percent}%`}>
      <span style={{ width: `${percent}%` }} />
    </div>
  );
}

export function KeyValue({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="ta-kv">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

export function Mono({ children }: { children: ReactNode }) {
  return <code className="ta-mono">{children}</code>;
}
