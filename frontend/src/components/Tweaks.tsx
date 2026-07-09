import { useState } from "react";
import { SlidersHorizontal } from "lucide-react";

const ACCENTS = [
  { a: "#58a6ff", b: "#79c0ff", name: "Blue" },
  { a: "#39d2c0", b: "#5fe3d3", name: "Cyan" },
  { a: "#bc8cff", b: "#d2b0ff", name: "Purple" },
  { a: "#f0883e", b: "#ff9d5c", name: "Orange" },
];
const DENSITIES = ["compact", "regular", "comfy"];

// Small "edit mode" island (matches the design's tweaks panel) for visual
// preferences — accent + density. Risk/status are data-driven, so no severity
// override here.
export function Tweaks({
  density,
  setDensity,
  accent,
  setAccent,
}: {
  density: string;
  setDensity: (d: string) => void;
  accent: string;
  setAccent: (a: { a: string; b: string }) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div id="tweaks">
      {open && (
        <div className="tw-panel">
          <div className="tw-row">
            <span className="label">Density</span>
            <div className="seg">
              {DENSITIES.map((d) => (
                <button key={d} className={density === d ? "on" : ""} onClick={() => setDensity(d)}>
                  {d}
                </button>
              ))}
            </div>
          </div>
          <div className="tw-row">
            <span className="label">Accent</span>
            <div className="sw-row">
              {ACCENTS.map((c) => (
                <div
                  key={c.a}
                  className={"sw-chip" + (accent === c.a ? " on" : "")}
                  style={{ background: c.a }}
                  title={c.name}
                  onClick={() => setAccent({ a: c.a, b: c.b })}
                />
              ))}
            </div>
          </div>
        </div>
      )}
      <div className="tw-toggle" onClick={() => setOpen((v) => !v)}>
        <SlidersHorizontal width={13} height={13} />
        Tweaks
      </div>
    </div>
  );
}
