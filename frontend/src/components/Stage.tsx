import { type ReactNode } from "react";

/**
 * Page shell. Centering and width are pure CSS (#stage: max-width + margin
 * auto) since the layout pivoted from the fixed 1920×1080 wall to a
 * scrollable page — the old JS translate/scale fit would shove the page
 * half off-screen.
 */
export function Stage({ density, children }: { density: string; children: ReactNode }) {
  return (
    <div id="viewport">
      <div id="stage" data-density={density}>
        {children}
      </div>
    </div>
  );
}
