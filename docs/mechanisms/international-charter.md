# International Charter Space and Major Disasters

## What it is

An international collaboration between 17 space agencies (as of 2026, growing from the original 3 in 1999: CNES, ESA, CSA) and satellite operators who commit to charitable, retasked acquisition of space-based data and rapid transmission to relief organisations during major natural or man-made disasters. Provides imagery only — not value-added mapping products — though in practice the supplier agencies and UNOSAT collaborate to produce analysis on top.

Member space agencies (partial list, current as of mid-2020s): CNES (France), ESA (EU), CSA (Canada), ISRO (India), JAXA (Japan), CONAE (Argentina), USGS / NOAA (USA), CNSA (China), DLR (Germany), KARI (Korea), UAESA (UAE), Roscosmos (Russia), VAST (Vietnam), EUMETSAT, ESA Copernicus.

URL: <https://disasterscharter.org/>.

## Eligible users

The Charter recognises three activation routes:

1. **Direct activation by an Authorised User**: each member state designates a small number of "Authorised Users" — typically civil-protection agencies, government relief organisations, or national-mandated disaster-management authorities. They can directly request activation for events in their own country.
2. **Activation via a sponsor Authorised User**: an AU from one member state can sponsor a request for a disaster in a non-member state with which they cooperate on relief.
3. **Activation via the UN**: UNOOSA (Vienna) and UNITAR/UNOSAT (Geneva) hold standing agreements with the Charter and can submit requests on behalf of any UN agency. This is the most common path for Bangladesh-flood activations.
4. **Activation for Asia-Pacific users via the Asian Disaster Reduction Centre (ADRC)**: ADRC is recognised as a Sentinel Asia partner and can submit Charter activation requests on behalf of national users in the Asia-Pacific region.

For Bangladesh specifically, activation typically flows through either the UN route (UNOSAT requests on behalf of UN agencies operating in-country) or the ADRC route. SPARRSO and DDM are not currently AUs themselves (verify against the current AU roster — this changes over time).

## What it provides

- **Coverage**: any major disaster (natural or technological). The Charter board reviews each activation request for severity threshold; minor events are not eligible.
- **Imagery types**: optical (multispectral) and SAR (X / C / L band) from member agency missions. Resolution ranges from 30 m (Landsat) to 30 cm (Maxar) depending on member contributions.
- **Speed**: imagery typically delivered within 24–48 hours of activation. Member agencies retask satellites where required.
- **Cost**: free to relief organisations. Imagery cannot be redistributed or used outside the activation context.

## What it does NOT provide

- **Value-added mapping**. The Charter delivers raw imagery. Conversion to flood-extent polygons, damage assessment, etc. is done by Project Managers (typically UNOSAT or one of the value-added member organisations like DLR-ZKI). For the demand side this means a Charter activation alone is not enough — pair with [UNOSAT Rapid Mapping](./unosat-rapid-mapping.md) for the analysis tier.
- **Pre-event imagery**. The Charter activates for response, not preparedness. Pre-event reference imagery has to come from open archives (Sentinel-1/2, Landsat) or commercial archives separately.
- **Continuous monitoring**. Each activation is event-bounded with a defined start and end.

## Activation procedure (from the Charter and from ESCAP 2017 Appendix 1)

1. Authorised User identifies the event meets activation criteria.
2. Submit activation request via <https://disasterscharter.org/web/guest/activating-the-charter> with disaster type, location (KML or bbox coordinates preferred), date, affected population, contact information.
3. Charter on-duty officer (24/7 rotation) reviews and activates.
4. Member agencies are tasked; first imagery typically available 24–48 h after activation.
5. Project Manager (usually appointed at activation) coordinates value-added work.
6. AU downloads imagery and value-added products from the Charter portal; uploads generated maps back to the portal for record.

## Operational notes for retrieval systems

- The Charter portal carries a public record of every past activation, the imagery delivered, and the products produced. This is a high-value retrieval corpus for any disaster-management evaluation task — past activations are queryable by event type, country, year. Bangladesh activations have happened repeatedly for floods (2017, 2020, 2022, 2024) and cyclones (Sidr 2007, Mocha 2023).
- Member agency contributions shift year to year; some members are more responsive to Asia-Pacific events than others. Historical activation records implicitly reveal which members typically contribute for which event types.
- The Charter is **not a substitute for free continuous-monitoring tools** like Sentinel-1 — it is a step-up for the response phase only.

## Connects to

- [UNOSAT Rapid Mapping](./unosat-rapid-mapping.md) — typically does the value-added analysis on top of Charter imagery for UN activations.
- [Sentinel Asia](./sentinel-asia.md) — the Asia-Pacific regional equivalent (with overlapping membership and complementary activation paths).
- [Copernicus EMS](./copernicus-ems.md) — the EU's standing emergency mapping service; different governance, similar product output.
- Parent framework: [seven-step procedural framework](../disaster-response-procedural-framework.md) — Charter activation is a Step 4 action.
- Source: [ESCAP 2017](../sources/escap-2017-procedural-guidelines.md), Appendix 1 (raw imagery providers) and Appendix 2 (services providers).
