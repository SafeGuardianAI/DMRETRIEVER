import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import V3Dashboard from "./v3/V3Dashboard";
import "./styles.css";

// Two pages, one bundle: #/ = event control room (GeoPackage view),
// #/v3 = incident monitor (scripts/app_v3.py artefacts). Hash routing keeps
// the static build servable from anywhere (no history-API rewrites needed).
function Router() {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => {
    const onHash = () => setHash(location.hash);
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  return hash.startsWith("#/v3") ? <V3Dashboard /> : <App />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Router />
  </StrictMode>,
);
