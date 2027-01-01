import { useEffect, useRef } from "react";

const activeModalStack: symbol[] = [];

/**
 * Handles Escape-to-close (respecting nested modal stacking and busy states)
 * and restores focus to the triggering element when the modal closes or unmounts.
 */
export function useModalBehavior(
  active: boolean,
  onClose: () => void,
  disabled = false
): void {
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const disabledRef = useRef(disabled);
  disabledRef.current = disabled;

  useEffect(() => {
    if (!active) return;

    const token = Symbol("modal");
    activeModalStack.push(token);

    const previouslyFocused =
      typeof document !== "undefined" && document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      if (activeModalStack[activeModalStack.length - 1] !== token) return;
      if (disabledRef.current) return;
      event.preventDefault();
      onCloseRef.current();
    }

    window.addEventListener("keydown", handleKeyDown);

    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      const idx = activeModalStack.lastIndexOf(token);
      if (idx !== -1) {
        activeModalStack.splice(idx, 1);
      }
      if (previouslyFocused && previouslyFocused.isConnected) {
        previouslyFocused.focus();
      }
    };
  }, [active]);
}
