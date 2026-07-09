# Disaster-response procedural framework — the seven steps

A canonical operating model for how a National Disaster Management Authority (NDMA) should request and use space-based information during emergency response, originally formalised by ESCAP / UN-SPIDER / UNOSAT / AHA Centre in 2017 and field-tested across ASEAN countries. The framework is the demand-side complement to the IWG-SEM Emergency Mapping Guidelines (the supply-side equivalent for mapping providers).

For retrieval-system design this framework defines **seven distinct query-intent classes** that a disaster-management retrieval model needs to serve, each with a different temporal profile, evidence type, and user role.

## The seven steps

### Step 1 — EVALUATE: decide if you need Earth-observation support

The NDMA collects disaster scenario information (event type, location, severity, time of occurrence, evolution) and decides whether space-based information is required at all. Many smaller events are best served by ground-based reporting alone. Output: a go/no-go decision plus a documented rationale.

**Retrieval intent**: situational-context queries — "what is happening, where, how big". Evidence: live news, social media, sensor networks, ground reports. Latency: minutes.

### Step 2 — IDENTIFY: perform geo-information needs analysis

Map the disaster scenario to a catalogue of standard geospatial products (flood-extent maps, damage assessment, population exposure, infrastructure impact, evacuation routing). Consolidate requirements across stakeholder agencies (search-and-rescue, health, agriculture, infrastructure). Output: a prioritised list of required products with target spatial resolution, temporal cadence, and accuracy.

**Retrieval intent**: product-catalogue lookup — "what product type answers this decision question". Evidence: provider documentation, prior post-event reports, decision-maker SOPs. Latency: hours.

### Step 3 — ASSESS: assess your operational capabilities

Determine in-house vs external-mechanism handling. Capabilities assessment covers technical (GIS staff, processing software, storage), institutional (authorised access to which mechanisms), and operational (ability to deliver under pressure). Capabilities review re-checks readiness against the current event's specifics. Output: a routing decision for each product — handle internally, request via national bilateral agreement, escalate to regional/international mechanism.

**Retrieval intent**: capability and authority queries — "do we have access to X, who needs to sign off, what are the SLA constraints". Evidence: organisational charts, MoUs, mechanism membership rosters. Latency: hours to days.

### Step 4 — REQUEST: make your request

Submit the formal request via the appropriate mechanism. Procedures differ by mechanism — the four most important are [International Charter](./mechanisms/international-charter.md), [Sentinel Asia](./mechanisms/sentinel-asia.md), [UNOSAT Rapid Mapping](./mechanisms/unosat-rapid-mapping.md), and [Copernicus EMS](./mechanisms/copernicus-ems.md), each with its own activation pathway, eligible users, and turnaround. Track activation status; chase if turnaround exceeds expected SLA. Output: confirmed activation IDs and delivery schedule.

**Retrieval intent**: procedural how-to — "how do I activate X for this event type". Evidence: mechanism documentation, prior activation records, contact directories. Latency: minutes (must be fast and accurate).

### Step 5 — SHARE: disseminate to relevant authorities

Develop an information dissemination matrix mapping each product to its downstream recipients (rescue agencies, health, infrastructure, civil protection, NGOs, public). Deliver in formats each recipient can use — most national-level recipients want PDF + shapefile/KMZ; field teams want geo-PDF on a tablet; the public wants web map or dashboard. Output: delivered products with confirmation of receipt.

**Retrieval intent**: routing and dissemination — "who needs this product and in what format". Evidence: response plans, contact directories, format conventions. Latency: hours.

### Step 6 — INTEGRATE: ensure product utilisation

Use the products in actual decisions — not as wallpaper. Develop downstream capacity and skills so recipients can read, interpret, and act on geospatial products under stress. The doc flags that many SEM products are produced but unused because recipients lack training. Output: documented decisions traceable to specific products.

**Retrieval intent**: training and interpretation — "what does this product show, what action does it imply". Evidence: training materials, prior worked examples, decision support templates. Latency: planning-phase, not real-time.

### Step 7 — REFLECT: provide feedback

Real-time feedback during the event (each product / service) covering timeliness, accuracy/reliability, appropriateness — delivered via phone, instant message, or email. Post-event detailed feedback via face-to-face meeting or comprehensive report. Post-event debrief identifies lessons learned, feeds back into provider workflows and into future SOPs. Output: feedback records, post-event report, updated SOPs.

**Retrieval intent**: post-event lessons-learned — "what worked, what didn't, what changed in the SOP". Evidence: after-action reports, debrief minutes, SOP revision history. Latency: weeks to months.

## Why this matters for DMRetriever

The seven steps define **seven distinct retrieval-evaluation tasks** with different ground-truth corpora, query distributions, and relevance criteria. A retrieval model trained for disaster management should be evaluated against each separately:

| Step | Intent class | Typical query distribution | Evidence corpus |
|---|---|---|---|
| Evaluate | Situational | Newswire-style WH-questions | News, social media, sensor feeds |
| Identify | Product lookup | Specification-style ("which product for X") | Provider docs, post-event reports |
| Assess | Capability | Yes/no, list-of-X | Org charts, MoUs, rosters |
| Request | Procedural how-to | Step-by-step | Mechanism docs, activation records |
| Share | Routing | Recipient lookup | Response plans, directories |
| Integrate | Training | Conceptual + worked-example | Training materials, templates |
| Reflect | Lessons learned | Comparative ("what went well") | AARs, debriefs |

This mapping is potentially useful when constructing the [DisastIR](../README.md) evaluation taxonomy or when generating synthetic queries for difficulty-aware progressive instruction fine-tuning (Step 3 of the DMRetriever training framework).

## Source

Primary: [ESCAP 2017 Procedural Guidelines](./sources/escap-2017-procedural-guidelines.md) — see Figure 1 (use case diagram, p. 11) for the original visualisation.

Complementary supply-side framework: IWG-SEM Emergency Mapping Guidelines (latest version published via UN-SPIDER knowledge portal). The IWG-SEM guidelines define the corresponding workflow on the *provider* side and use the same seven-step vocabulary in their structure.
