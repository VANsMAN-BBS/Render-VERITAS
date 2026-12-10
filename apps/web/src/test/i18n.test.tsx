import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider, useI18n } from "../i18n";

function LanguageProbe() {
  const { t, language, setLanguage } = useI18n();
  return (
    <div>
      <span data-testid="lang">{language}</span>
      <span data-testid="label">{t("nav.workbench")}</span>
      <button onClick={() => setLanguage("en-US")}>switch</button>
    </div>
  );
}

describe("i18n", () => {
  it("defaults to zh-CN and switches all UI labels", async () => {
    render(<I18nProvider><LanguageProbe /></I18nProvider>);
    expect(screen.getByTestId("lang")).toHaveTextContent("zh-CN");
    expect(screen.getByTestId("label")).toHaveTextContent("工作台");
    fireEvent.click(screen.getByText("switch"));
    expect(await screen.findByTestId("lang")).toHaveTextContent("en-US");
    expect(screen.getByTestId("label")).toHaveTextContent("Workbench");
    expect(window.localStorage.getItem("ta.language")).toBe("en-US");
  });
});
