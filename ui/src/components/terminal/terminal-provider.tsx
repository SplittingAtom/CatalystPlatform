"use client";

import {
  createContext,
  useContext,
  useState,
  useCallback,
  useEffect,
  useMemo,
  type ReactNode,
} from "react";

interface TerminalContextType {
  isOpen: boolean;
  isMinimized: boolean;
  panelHeight: number;
  connectionStatus: "disconnected" | "connecting" | "connected";
  toggle: () => void;
  open: () => void;
  close: () => void;
  minimize: () => void;
  maximize: () => void;
  setPanelHeight: (height: number) => void;
  setConnectionStatus: (status: "disconnected" | "connecting" | "connected") => void;
}

const TerminalContext = createContext<TerminalContextType | null>(null);

import { STORAGE_KEYS } from "@/lib/constants";

const STORAGE_KEY_HEIGHT = STORAGE_KEYS.TERMINAL_HEIGHT;
const DEFAULT_HEIGHT = 300;

export function TerminalProvider({ children }: { children: ReactNode }) {
  const [isOpen, setIsOpen] = useState(false);
  const [isMinimized, setIsMinimized] = useState(false);
  const [panelHeight, setPanelHeightState] = useState(DEFAULT_HEIGHT);
  const [connectionStatus, setConnectionStatus] = useState<
    "disconnected" | "connecting" | "connected"
  >("disconnected");

  // Restore panel height from localStorage
  useEffect(() => {
    const savedHeight = localStorage.getItem(STORAGE_KEY_HEIGHT);
    if (savedHeight) {
      const h = parseInt(savedHeight, 10);
      if (h >= 150 && h <= 800) {
        setPanelHeightState(h);
      }
    }
  }, []);

  const setPanelHeight = useCallback((height: number) => {
    const clamped = Math.max(150, Math.min(height, window.innerHeight * 0.7));
    setPanelHeightState(clamped);
    localStorage.setItem(STORAGE_KEY_HEIGHT, String(clamped));
  }, []);

  const toggle = useCallback(() => {
    setIsOpen((prev) => {
      if (prev) {
        setIsMinimized(false);
      }
      return !prev;
    });
  }, []);

  const open = useCallback(() => {
    setIsOpen(true);
    setIsMinimized(false);
  }, []);

  const close = useCallback(() => {
    setIsOpen(false);
    setIsMinimized(false);
  }, []);

  const minimize = useCallback(() => {
    setIsMinimized(true);
  }, []);

  const maximize = useCallback(() => {
    setIsMinimized(false);
  }, []);

  // Global keyboard shortcut: Ctrl+` toggles terminal
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.ctrlKey && e.key === "`") {
        e.preventDefault();
        setIsOpen((prev) => {
          if (prev) setIsMinimized(false);
          return !prev;
        });
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, []);

  const contextValue = useMemo(
    () => ({
      isOpen,
      isMinimized,
      panelHeight,
      connectionStatus,
      toggle,
      open,
      close,
      minimize,
      maximize,
      setPanelHeight,
      setConnectionStatus,
    }),
    [
      isOpen,
      isMinimized,
      panelHeight,
      connectionStatus,
      toggle,
      open,
      close,
      minimize,
      maximize,
      setPanelHeight,
      setConnectionStatus,
    ]
  );

  return (
    <TerminalContext.Provider value={contextValue}>
      {children}
    </TerminalContext.Provider>
  );
}

export function useTerminalContext() {
  const ctx = useContext(TerminalContext);
  if (!ctx) {
    throw new Error("useTerminalContext must be used within TerminalProvider");
  }
  return ctx;
}
