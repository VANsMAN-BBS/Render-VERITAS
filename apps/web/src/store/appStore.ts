import { create } from "zustand";

export interface AppState {
  currentProjectId: string | null;
  lastRunId: string | null;
  lastRunProjectId: string | null;
  onboardingComplete: boolean;
  setCurrentProjectId: (value: string | null) => void;
  setLastRunId: (value: string | null, projectId?: string | null) => void;
  setOnboardingComplete: (value: boolean) => void;
}

function read(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string | null): void {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch {
    // Non-secret UI preference only; storage failure is non-fatal.
  }
}

export const useAppStore = create<AppState>((set) => ({
  currentProjectId: read("ta.currentProject"),
  lastRunId: read("ta.lastRun"),
  lastRunProjectId: read("ta.lastRunProject"),
  onboardingComplete: read("ta.onboardingComplete") === "true",
  setCurrentProjectId: (value) => {
    write("ta.currentProject", value);
    set((state) => {
      if (value !== state.currentProjectId) {
        write("ta.lastRun", null);
        write("ta.lastRunProject", null);
        return { currentProjectId: value, lastRunId: null, lastRunProjectId: null };
      }
      return { currentProjectId: value };
    });
  },
  setLastRunId: (value, projectId = null) => {
    write("ta.lastRun", value);
    write("ta.lastRunProject", projectId);
    set({ lastRunId: value, lastRunProjectId: projectId });
  },
  setOnboardingComplete: (value) => {
    write("ta.onboardingComplete", value ? "true" : null);
    set({ onboardingComplete: value });
  },
}));
