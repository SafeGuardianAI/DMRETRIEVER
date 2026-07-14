# Stakeholder Presentation: Bangladesh Flood Monitoring Platform
## System Architecture, Data Sources, and Retrieval Methods (Monsoon 2026)

This document contains a slide-by-slide structure, content, design guidance, and copy-pasteable chart generation prompts (using Mermaid and standard visualization descriptions) for building a presentation deck for stakeholders.

---

## Slide 1: Title Slide & Core Mission
### Slide Content
* **Title:** The Bangladesh Flood Monitoring Platform
* **Subtitle:** System Architecture, Multi-Source Ingestion, and Specialized AI Retrieval (Monsoon 2026)
* **Presenter:** DMRetriever Project Team
* **Objective:** Enable prediction-first flood monitoring using a four-stage **Predict → Monitor → Verify → Deliver** workflow.

### Visual Suggestion
A dark theme with a clean background. Use a primary color of deep ocean blue (#1a365d) and accent colors of signal green (#2f855a) for verification and warning orange (#dd6b20) for flood alerts.

### Chart / Visual Prompt (Mermaid Flowchart)
```mermaid
graph TD
    classDef default fill:#f7fafc,stroke:#cbd5e0,stroke-width:2px,color:#2d3748;
    classDef stage fill:#ebf8ff,stroke:#3182ce,stroke-width:2px,color:#2b6cb0,font-weight:bold;
    
    P[Predict] -->|Trigger| M[Monitor]
    M -->|Triage Queue| V[Verify]
    V -->|Export / API| D[Deliver]
    
    class P,M,V,D stage;
```

---

## Slide 2: Executive Summary
### Slide Content
* **Unified Web Platform:** FastAPI backend (`api/`) and React client (`frontend/src/`) powering operator dashboards.
* **Dual Persistence Paradigms:** 
  * **Relational GeoPackage** (`Bangladesh_Floods.gpkg`) for historical events and discrete analytics.
  * **Flat-File JSON/JSONL Store** (`social_signals.json`, `stream_signals.jsonl`) for live, always-on incident monitoring.
* **Streamlit Compatibility:** Direct read/write compatibility with legacy Streamlit consoles, ensuring zero data duplication or migration friction.
* **External Integrations:** Zero local storage for on-demand services (Google Earth Engine, Google Flood Hub, DMRetriever Reranker, Anthropic Claude, Street View, OSM Overpass).

### Visual Suggestion
Split-screen layout: left side displays the architectural layers, and the right side highlights the dual persistence model.

### Chart / Visual Prompt (Mermaid Architecture Diagram)
```mermaid
graph LR
    subgraph Ingestion["1. Ingestion Layer"]
        B[Batch & Trigger Scripts]
    end

    subgraph Storage["2. Persistence Layer"]
        GPKG[(Event GeoPackage<br>SQLite / OGC)]
        Flat[(Flat JSON/JSONL<br>Report Store)]
    end

    subgraph API["3. FastAPI Routers"]
        D_API[Dashboard API<br>api/main.py]
        I_API[Incident API<br>api/v3.py]
    end

    subgraph Frontend["4. React Console"]
        D_UI[Event Console<br>App.tsx]
        I_UI[Triage Console<br>v3/V3Dashboard.tsx]
    end

    B --> GPKG
    B --> Flat
    GPKG --> D_API
    Flat --> I_API
    D_API --> D_UI
    I_API --> I_UI

    classDef storage fill:#fffaf0,stroke:#dd6b20,stroke-width:2px;
    classDef api fill:#ebf8ff,stroke:#3182ce,stroke-width:2px;
    classDef ui fill:#f0fff4,stroke:#38a169,stroke-width:2px;
    class GPKG,Flat storage;
    class D_API,I_API api;
    class D_UI,I_UI ui;
```

---

## Slide 3: Data Source Inventory (Sources - Part 1)
### Slide Content
* **Bilingual Collection:** Unified 114-term vocabulary (Bangla hazard/response, 24 districts, 9 rivers, English fallbacks) to query all text lanes.
* **Free Authoritative Feeds:**
  * **Google Flood Hub:** Gauge telemetry, warnings, and inundation polygons (triggers geofenced search windows).
  * **GDELT DOC 2.0:** Global media indexing (6-second throttle, strict bilingual query syntax).
  * **YouTube Data API v3:** Video-based updates (bilingual queries).
  * **RSS Feeds:** Local mainstream Bangladesh media (ReliefWeb, Daily Star, TBS, Prothom Alo).
* **Social & Community Ingestion:**
  * **Telegram:** Watchlist-driven Telethon MTProto stream with media download at fetch time.
  * **Mastodon:** Tag-driven public timelines.

### Visual Suggestion
A clean grid list mapping feeds, API methods, and language support, highlighting the unified bilingual search capabilities.

---

## Slide 4: Paid & Blocked Ingestion Channels (Sources - Part 2)
### Slide Content
* **Paid Community Scrapers (Apify platform):**
  * **X/Twitter Scraper:** Advanced query syntax mirroring GDELT. Capped at 50 results per live run to manage costs (approx. $0.18/1k results).
  * **Facebook Groups Scraper:** The only programmatic route to retrieve local hyper-local groups (e.g., Feni, Halishahar Chittagong).
* **Current Action Items & Blocked Sources:**
  * **Bluesky:** Public endpoint 403-blocked network-wide. Action: configure app-passwords in env.
  * **ReliefWeb RSS:** Approved API application name needed. Action: register and set `RELIEFWEB_APPNAME`.
  * **Facebook Pages:** Awaiting curated `page_id` rows in the watchlist.

### Visual Suggestion
Use a column layout to compare **Active & Paid** against **Blocked/Awaiting Action** to give stakeholders clear operations metrics.

### Chart / Visual Prompt (Cost vs. Density Quadrant)
```
         High Ingestion Density
             |
             |  * Telegram (Free, High)
             |  * FB Groups (Paid, High)
             |
Free --------+-------- Paid (Apify)
             |
             |  * GDELT (Free, Low)
             |  * X/Twitter (Paid, Low)
             |
          Low Ingestion Density
```

---

## Slide 5: DMRetriever - ACL 2026 Core Method
### Slide Content
* **The Problem:** General domain retrievers fail to handle specialized search intents inherent to disaster management.
* **The Solution:** **DMRetriever**, the first series of dense retrieval models (33M to 7.6B parameters) tailored for disaster management.
* **ACL 2026 Accepted:** Peer-reviewed and validated by the ACL community.
* **High Parameter Efficiency:**
  * Our **596M** model outperforms baselines **13.3x** larger.
  * Our **33M** model exceeds general baselines using only **7.6%** of their parameters.
* **Dataset Foundation:** Evaluated on the custom **DisastIR** benchmark across six distinct search intents.

### Visual Suggestion
Highlight the ACL 2026 acceptance with a badge style. Use a table to display performance gains over baselines.

---

## Slide 6: Model Evaluation & Performance (Methods - Part 2)
### Slide Content
* **Intents Evaluated:** QA, Document QA (QAdoc), Tweet Retrieval (TW), Fact Checking (FC), Natural Language Inference (NLI), Semantic Textual Similarity (STS).

### Performance in DisastIR-Test Benchmark:
| Model Size Group | Baseline Model | Baseline Avg. | DMRetriever (Ours) | Absolute Gain |
| :--- | :--- | :---: | :---: | :---: |
| **Small (≤109M)** | bge-base-en-v1.5 (109M) | 53.45 | **59.97 (109M)** | **+6.52** |
| **Medium (335M)** | arctic-embed-m-v2.0 (305M) | 55.84 | **62.85 (335M)** | **+7.01** |
| **Large (596M)** | inf-retriever-v1-1.5b (1.5B) | 65.01 | **67.55 (596M)** | **+2.54** |
| **XL (7.6B)** | NV-Embed-v2 (7.9B) | 64.80 | **71.37 (7.6B)** | **+6.57** |

### Visual Suggestion
Create a grouped bar chart displaying baseline averages vs. DMRetriever performance at each scale.

### Chart / Visual Prompt (Python Matplotlib Code for Grouped Bar Chart)
```python
# To generate the performance comparison chart:
import matplotlib.pyplot as plt
import numpy as np

labels = ['Small', 'Medium', 'Large', 'XL']
baselines = [53.45, 55.84, 65.01, 64.80]
dmretriever = [59.97, 62.85, 67.55, 71.37]

x = np.arange(len(labels))
width = 0.35

fig, ax = plt.subplots(figsize=(8, 5))
rects1 = ax.bar(x - width/2, baselines, width, label='Best General Baseline', color='#cbd5e0')
rects2 = ax.bar(x + width/2, dmretriever, width, label='DMRetriever (Ours)', color='#3182ce')

ax.set_ylabel('Avg Score (DisastIR-Test)')
ax.set_title('DMRetriever vs General Domain Baselines')
ax.set_xticks(x)
ax.set_xticklabels(labels)
ax.legend()
plt.tight_layout()
plt.show()
```

---

## Slide 7: Three-Stage Training Framework (Methods - Part 3)
### Slide Content
To adapt both encoder-only and decoder-only models to the disaster domain, we apply a 3-stage pipeline:

1. **Stage 1: Bidirectional Attention Adaptation**
   * Prepares decoder-only structures for retrieval tasks by enabling bidirectional attention routing.
2. **Stage 2: Unsupervised Contrastive Pre-training**
   * Pulls domain-specific terminology (e.g. flood names, organizations, warning jargon) closer in vector space without manual labels.
3. **Stage 3: Difficulty-Aware Progressive Instruction Fine-tuning**
   * Uses synthesized hard-negative pairs and task instructions to fine-tune final retrieval and ranking scores.

### Visual Suggestion
A horizontal step-by-step layout indicating a progression from Stage 1 to Stage 3.

### Chart / Visual Prompt (Mermaid Flowchart)
```mermaid
graph LR
    S1[Stage 1:<br>Bidirectional Attention] --> S2[Stage 2:<br>Unsupervised Contrastive Pre-training]
    S2 --> S3[Stage 3:<br>Difficulty-Aware Instruction Fine-Tuning]
    
    classDef stage fill:#ebf8ff,stroke:#3182ce,stroke-width:2px,color:#2b6cb0;
    class S1,S2,S3 stage;
```

---

## Slide 8: Verification Methods: Sentinel-1 SAR & Optical
### Slide Content
* **Sentinel-1 SAR Change Detection:** Uses Earth Engine to run the UN-SPIDER change detection methodology (compares pre-event 45-day baseline to post-event 10-day window).
* **Point-in-Polygon Containment:**
  * Uses `shapely`'s prepared union geometry.
  * Ingested reports are flagged as `inside` or `outside` the actual SAR-derived flood extent.
* **Optical Verification (Sentinel-2):** Fallback before/after imagery compiled when cloud cover is under 20% within a 30-day window.
* **VIIRS Nighttime-Lights Outage:** Compares baseline vs. event grids to identify power grid dropouts (Delivery Package C).

### Visual Suggestion
Use icon-based blocks for the four methods: Sentinel-1, Sentinel-2, Shapely containment, and VIIRS outage.

---

## Slide 9: Operator Workstation: Triage and Action
### Slide Content
* **Interactive Triage Queue:** Grouped by source lane, order-ranked by the DMRetriever model.
* **Geo-Centroid Jittering:** Reports resolving only to admin boundaries (district/upazila) are dynamically jittered to prevent overlapping map pins.
* **Street View Probe:** Server-side coverage metadata check to prevent empty panorama displays in rural regions.
* **VLM-Assisted Geolocation:** Claude Vision extracts scene features and compares them with nearby OSM landmark geometries (OpenStreetMap Overpass API).
* **Client-Side Selection Model:** Fast, URL-hash-persistent sorting, filtering, and CSV export without repeated server requests.

### Visual Suggestion
A mock design of the dashboard panels: Left panel has the triage list, middle contains the Leaflet map with SAR extents, right displays Street View and satellite thumbnails.

---

## Slide 10: Summary & Monsoon 2026 Roadmap
### Slide Content
* **Deliverables Package Compliance:**
  * **Package A (Pilot):** Fully ready. 250 reports / 30 verified.
  * **Package B (Standard - Client Spec):** Core functionality implemented. Action item: resolve picture counts (needs consistent photo attachment lanes).
  * **Package C (Full Season):** Advanced capabilities (VIIRS outage detection, VLM geolocation) are prototype-ready but require final pipeline orchestration.
* **Next Steps:**
  1. Unblock Bluesky and ReliefWeb lanes in production.
  2. Implement automated cron triggers during peak monsoon.
  3. Validate photo attachments for Package B compliance.

### Visual Suggestion
A status checklist dashboard with color-coded badges for Package statuses: Package A (Green), Package B (Yellow/Warning), Package C (Blue/Roadmap).
