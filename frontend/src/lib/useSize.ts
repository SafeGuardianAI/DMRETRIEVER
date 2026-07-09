import { useEffect, useRef, useState } from "react";

// Measure a host element so SVG charts render at real pixel size (avoids the
// text distortion that preserveAspectRatio="none" would cause).
export function useSize<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [size, setSize] = useState({ w: 300, h: 100 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      setSize({ w: el.clientWidth || 300, h: el.clientHeight || 100 });
    });
    ro.observe(el);
    setSize({ w: el.clientWidth || 300, h: el.clientHeight || 100 });
    return () => ro.disconnect();
  }, []);
  return { ref, ...size };
}
