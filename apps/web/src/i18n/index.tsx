import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { zhCN, enUS } from "./dictionaries";

export type Language = "zh-CN" | "en-US";

interface I18nContextValue {
  language: Language;
  setLanguage: (language: Language) => void;
  t: (key: string, params?: Record<string, string | number>) => string;
  formatDate: (value?: string | null) => string;
  formatNumber: (value?: number | null) => string;
}

const dictionaries: Record<Language, Record<string, string>> = {
  "zh-CN": zhCN,
  "en-US": enUS,
};

const I18nContext = createContext<I18nContextValue | null>(null);

function readLanguage(): Language {
  try {
    const stored = window.localStorage.getItem("ta.language");
    if (stored === "en-US" || stored === "zh-CN") return stored;
  } catch {
    // UI preference only.
  }
  return "zh-CN";
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [language, setLanguageState] = useState<Language>(readLanguage);
  const setLanguage = useCallback((value: Language) => {
    setLanguageState(value);
    try {
      window.localStorage.setItem("ta.language", value);
    } catch {
      // Non-secret UI preference only.
    }
  }, []);
  const value = useMemo<I18nContextValue>(() => {
    const dictionary = dictionaries[language];
    const t = (key: string, params?: Record<string, string | number>) => {
      let text = dictionary[key] ?? dictionaries["zh-CN"][key] ?? key;
      if (params) {
        for (const [name, item] of Object.entries(params)) {
          text = text.replaceAll(`{${name}}`, String(item));
        }
      }
      return text;
    };
    return {
      language,
      setLanguage,
      t,
      formatDate: (input?: string | null) => {
        if (!input) return "—";
        const date = new Date(input);
        return Number.isNaN(date.getTime())
          ? input
          : new Intl.DateTimeFormat(language, {
              dateStyle: "medium",
              timeStyle: "short",
            }).format(date);
      },
      formatNumber: (input?: number | null) =>
        input == null ? "—" : new Intl.NumberFormat(language).format(input),
    };
  }, [language, setLanguage]);
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  const value = useContext(I18nContext);
  if (!value) throw new Error("useI18n must be used inside I18nProvider");
  return value;
}

const errorKeys: Record<string, string> = {
  UNAUTHORIZED: "error.unauthorized",
  AUTHENTICATION_FAILED: "error.unauthorized",
  PROVIDER_AUTHENTICATION_FAILED: "error.provider_auth",
  PROVIDER_CONNECTION_FAILED: "error.provider_connection",
  PROVIDER_TIMEOUT: "error.provider_timeout",
  PROVIDER_RATE_LIMITED: "error.provider_rate",
  PROVIDER_RESPONSE_INVALID: "error.provider_response",
  PROVIDER_CONFIG_ERROR: "error.provider_config",
  PROVIDER_NOT_FOUND: "error.provider_config",
  MODEL_NOT_FOUND: "error.model_not_found",
  VALIDATION_ERROR: "error.validation",
  PROJECT_NOT_FOUND: "error.project_not_found",
  INVALID_FILE: "error.invalid_file",
  FILE_TOO_LARGE: "error.file_too_large",
  UNSUPPORTED_FORMAT: "error.unsupported_format",
  STORAGE_ERROR: "error.storage",
  STORAGE_CORRUPTED: "error.storage",
  REPORT_DATASET_ERROR: "error.report_dataset",
  LOCAL_SECURITY_REJECTED: "error.local_security",
  CSRF_FAILED: "error.csrf",
  RUN_STATE_ERROR: "error.run_state",
  RUN_NOT_FOUND: "error.run_not_found",
  PROMPT_ERROR: "error.prompt",
  TASK_BUILD_FAILED: "error.validation",
};

export function errorMessageKey(code?: string): string {
  return (code && errorKeys[code]) || "error.generic";
}
