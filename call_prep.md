# Project Alignment & Meeting Prep: Bangladesh Monsoon Tracking

**Date:** April 2025  
**Prepared for:** Rubiklab Alignment Call (Alejandro, Illitch, Sinan)  
**Subject:** 4-Stream Data Integration & Historical Dry Run for Bangladesh Monsoon Tracking  

---

## 1. Proposed Analytical Questions & Types of Outputs

By combining satellite/weather data, localized surveys, social media signals, and regional press, the platform can move beyond static mapping to address complex humanitarian, political, and communication dynamics.

### A. The Reporting Gap (Under-Reporting Analysis)
* **Core Inquiry:** Where are physical flood events occurring that receive disproportionately low coverage in national media or social channels?
* **Methodology:** Cross-reference physical inundation footprints (`Sentinel-1 SAR` and `FFWC water levels`) with regional press volume (`GDELT` / local news) and geolocated social media signals.
* **Output:** A spatial "attention anomaly" map layer. This highlights geographic areas where high water levels or rapid discharge coincide with low media/social volume, helping to identify "silent" local crises.

### B. Vulnerability-Weighted Social Sentiment
* **Core Inquiry:** What are the primary urgent needs (food, medicine, shelter, rescue) voiced in highly vulnerable, flooded communities, and how does this correlate with field surveys?
* **Methodology:** Filter social media text (Facebook text, YouTube transcripts) and localized surveys from areas identified as highly vulnerable based on high population density (`Meta HRSL`) and lower relative wealth (`Meta RWI`).
* **Output:** A segmented feed of localized needs and sentiment categorized by administrative level (Upazilas), helping to ground-truth physical remote-sensing data with direct human experiences.

### C. Early Warning and Response Lag
* **Core Inquiry:** What is the delay between a physical flood forecast, actual inundation, and the peak of public discussion or local assistance requests?
* **Methodology:** Construct a temporal timeline tracing a flood event from forecast stage (`GloFAS` or Google Flood Hub), to physical inundation (`Sentinel-1`), to peak local news coverage and social media activity.
* **Output:** A temporal lag analysis (time-series chart) showing the timeline of communication. This helps evaluate the real-world utility and reach of early-warning systems.

### D. Ground-Truthing Surveys with Physical Signals
* **Core Inquiry:** How closely do the subjective experiences of disaster impact captured in field surveys align with objective remote-sensing and local news data?
* **Methodology:** Spatial overlay of geo-tagged survey responses with physical flood boundaries extracted during the exact same period.
* **Output:** Correlation profiles and joint visualization layers where survey points are displayed directly alongside physical water boundaries to evaluate localized self-reporting.

---

## 2. Draft Meeting Agenda (30–45 Minutes)

The primary goal of this initial call is to align on the project scope, introduce our existing technical foundations (`DMRetriever` and the geospatial wiki) as adaptable baselines, and define a clear pathway for a historical test run using 2024 monsoon data.

| Time | Topic | Lead | Focus / Deliverables |
| :--- | :--- | :--- | :--- |
| **00:00 - 00:05** | Welcome & Context | Illitch | High-level alignment on the client's core objectives for the June monsoon. |
| **00:05 - 00:15** | Technical Capabilities | Sinan | Brief demo of the `DMRetriever` framework (integrating weather, hydrology, GDELT, and YouTube). Highlight Bangladesh-specific layers (wealth index, building footprint, population). |
| **00:15 - 00:30** | Data Stream Integration | All | Discuss survey formats (Alejandro) and strategies for social media (Facebook/YouTube) and regional Bengali press. |
| **00:30 - 00:40** | The 2024 "Dry Run" Plan | All | Agree on a specific historical time window (e.g., July–August 2024) to test the pipeline and define sample deliverables for the end-client. |
| **00:40 - 00:45** | Next Steps | Illitch | Assign action items for data gathering and schedule the next technical check-in. |

---

## 3. Key Discussion Points for Internal Alignment

* **Historical Data Availability:** We have isolated flood timestamps corresponding to the 2024 monsoon. This provides a baseline to run historical searches for matching news coverage and social media discussion before the live deployment in June.
* **Social Media Scope:** Because Facebook and localized platforms are heavily restricted by API paywalls and privacy settings, we should discuss with Alejandro whether we focus on public pages, localized YouTube transcript analysis, or rely more heavily on the survey stream to capture community sentiment.
* **Survey Ingestion:** To integrate Alejandro's surveys into the `DMRetriever` visual dashboard, we will need to align on standard geocoding formats (such as lat/long coordinates or Upazila-level admin codes) early in the design phase.