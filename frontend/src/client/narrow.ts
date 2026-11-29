// The client page on a phone-sized screen (the page's own breakpoint, 760px):
// cards change shape or start folded there.
import { useEffect, useState } from "react";

const QUERY = "(max-width: 760px)";

export function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(
    () => window.matchMedia?.(QUERY).matches ?? false,
  );
  useEffect(() => {
    const list = window.matchMedia?.(QUERY);
    if (!list) return;
    const change = () => setNarrow(list.matches);
    list.addEventListener("change", change);
    return () => list.removeEventListener("change", change);
  }, []);
  return narrow;
}
