# Copernicus Emergency Management Service (CEMS)

## What it is

The Emergency Management Service tier of the EU's Copernicus programme — distinct from the *data* tier (Sentinel-1, Sentinel-2, etc. free satellite imagery on Scientific Data Hub). CEMS is the value-added service layer that produces ready-to-use crisis maps and analyses on demand, drawing on both Copernicus (Sentinel) and contributing-mission imagery (Maxar, Airbus, ICEYE, others).

Operates worldwide for "any major emergency situation requiring an immediate response," not restricted to EU territory. The service is implemented by JRC (Joint Research Centre) and partner consortia.

URL: <https://emergency.copernicus.eu/mapping/>.

## Three product modes

CEMS is structured into three modes with different SLAs and use cases:

1. **Rapid Mapping (CEMS-RM)**: 24/7 on-demand crisis mapping during the response phase. First product typically within 4–6 hours of activation; full delivery within 24–48 hours. Outputs: reference maps (pre-event situation), delineation maps (event extent), grading maps (damage classification), and situation update maps.
2. **Risk and Recovery Mapping (CEMS-RRM)**: longer-cycle preparedness and recovery-phase products — prevention, reconstruction planning, vulnerability assessment. Days to weeks turnaround.
3. **Validation Service (CEMS-VAL)**: third-party validation of mapping products against ground truth. Useful for post-event accuracy assessment.

## Eligible users

Per Copernicus EMS documentation:

- **EU Member States** civil protection agencies (primary clients).
- **European Commission services**.
- **International humanitarian organisations** including UN agencies, IFRC, NGOs with humanitarian mandates.
- **National disaster-management authorities** in non-EU countries via Authorised Users (typically UN agencies or EU-aligned partners).

For Bangladesh, activation typically flows via UN agencies operating in-country (UN-OCHA, IFRC) submitting the request through their CEMS access path. DDM does not directly activate CEMS but benefits from the products.

## What it provides

- **Map products**: reference, delineation, grading, situation update — each map type has a documented template per the IWG-SEM standard (see [Appendix 4 of ESCAP 2017](../sources/escap-2017-procedural-guidelines.md)).
- **Vector products**: GeoTIFF rasters of flood extent / damage classification, plus shapefile and KMZ for the same.
- **Reports**: PDF analytical reports accompanying the map products.
- **Imagery used**: Sentinel-1 SAR, Sentinel-2 MSI (free) plus contributing-mission imagery from Maxar, Airbus, ICEYE, Capella (procured by CEMS for the activation).
- **Cost**: free to authorised users.

## Activation procedure (from ESCAP 2017 Appendix 2)

1. Authorised User identifies event meets activation criteria.
2. Submit activation request via the CEMS Rapid Mapping portal at <https://emergency.copernicus.eu/mapping/ems/rapid-mapping-portfolio>.
3. CEMS service operator reviews request, confirms activation with assigned activation ID (format `EMSR-NNN`).
4. Service operator tasks contributing-mission imagery and assigns to consortium contractor for mapping.
5. First map products typically delivered within 4–6 hours via the activation page; full set within 24–48 hours.
6. All products are also published openly on the activation page after delivery — meaning past CEMS activations are a fully open queryable archive.

## Operational notes

- CEMS-RM activations are **publicly archived in full** — every past EMSR-NNN activation has its products visible at <https://emergency.copernicus.eu/mapping/list-of-activations-rapid>. This is one of the best public corpora of disaster impact products available, queryable by event type, country, date. As of mid-2026 the archive contains 700+ past activations including multiple Bangladesh flood and cyclone events.
- CEMS is **the most procedurally mature** of the four major mechanisms — products follow strict format conventions, the IWG-SEM standard is closely adhered to, and the activation portal is the gold standard for transparency.
- CEMS-RM has historically been less responsive than UNOSAT for purely-UN activations (slower confirmation, EU-aligned political prioritisation). For UN-channel requests, UNOSAT is usually faster; for parallel redundancy or for the EU side of a multi-channel response, CEMS is essential.
- **Comparative strength**: CEMS-RM produces the highest-quality cartographic output of the four mechanisms — printable, IWG-SEM-compliant maps with clear damage-grading legends suitable for direct inclusion in decision briefings.

## Connects to

- [International Charter](./international-charter.md) — separate but complementary mechanism; both can be activated in parallel for major events.
- [UNOSAT Rapid Mapping](./unosat-rapid-mapping.md) — sister UN-side service; cross-deduplicates with CEMS via the GDACS clearinghouse.
- [Sentinel Asia](./sentinel-asia.md) — Asia-Pacific regional equivalent.
- Parent framework: [seven-step procedural framework](../disaster-response-procedural-framework.md) — CEMS activation is a Step 4 action.
- Source: [ESCAP 2017](../sources/escap-2017-procedural-guidelines.md), Appendix 2.
