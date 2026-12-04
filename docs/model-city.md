# Model city: Auenbrunn

Demo data for Rouute: a fictional town of about 10,000 inhabitants, its 50 owners (departments and external organisations) and 150 people. Everything is fictional. Coordinates sit in a sparsely populated real-world area only so maps render. Emails use the reserved domain `example.invalid`, phones the fake range `+00 555 01xx`.

All data is structured (CSV/JSON). The generator `demo/scripts/generate-city.py` builds every file; re-run it after editing its tables (`python3 demo/scripts/generate-city.py`).

## Files (`seed/model-city/`)

| File | Content |
|---|---|
| `city.json` | Name, population, centre + radius, bounding box, boundary polygon (GeoJSON), 3 districts (Auenbrunn Centre, Oberdorf, Seeleiten). Used for "location must be within the municipality". |
| `departments.csv` | 50 owners: `id, name, level, parent_id, kind, description, handles, does_not_handle, contact_email, contact_phone, hours`. `handles` and `does_not_handle` are semicolon lists; the latter names the rerouting target, so adjacent units are distinguishable. |
| `people.csv` | 3 people per owner (150): `id, department_id, name, email, role_title, role_kind, job_description, can_accept_reject, shift`. |
| `category_owner.csv` | All 100 categories of `seed/categories.csv`, one primary owner each, plus an optional `secondary_department_id` for deliberately ambiguous cases (pothole on a regional road, sinkhole from a pipe, e-scooter blocking a sidewalk). |

`kind`: `ticket` (owns at least one category), `internal_only` (Mayor's Office, Finance, IT, Planning, Social Services, Housing: 3 people, no category, only receive misrouted tickets), `pseudo` (Registry = the unsorted pile with 3 human routers, and the private-property flag).

`level`: `municipal` (35), `regional` (4), `state` (4), `company` (6), `private_flag` (1).

## Org chart

```mermaid
flowchart LR
  subgraph municipal["Municipal"]
    mayor["Mayor's Office"]
    registry["Registry (unsorted pile)"]
    finance["Finance Office"]
    it["IT Office"]
    planning["Planning Office"]
    techserv["Technical Services"]
    roads_maint["Roads Maintenance"]
    sidewalks["Sidewalks & Cycle Paths"]
    traffic_signs["Traffic Signs & Markings"]
    parking["Parking Management"]
    winter["Winter Service"]
    lighting["Public Lighting"]
    waste_coll["Waste Collection"]
    street_clean["Street Cleaning"]
    public_toilets["Public Toilets"]
    bridges["Bridges & Structures"]
    parks["Parks & Greenery"]
    trees["Tree Care"]
    playgrounds["Playgrounds & Sports Grounds"]
    cemeteries["Cemeteries & Memorials"]
    water_supply["Water Supply"]
    sewer["Sewer"]
    stormwater["Stormwater"]
    flood["Flood Protection"]
    bldg_permits["Building Permits"]
    bldg_inspection["Building Inspection"]
    muni_property["Municipal Property"]
    schools_fac["Schools & Kindergartens Facilities"]
    culture["Culture & Library"]
    police["Municipal Police"]
    fire_vol["Volunteer Fire Brigade"]
    environment["Environment Office"]
    animal["Animal Control"]
    social["Social Services"]
    housing["Housing Office"]
  end
  subgraph regional["Regional"]
    road_regional["Regional Road Authority"]
    water_regional["Regional Water Utility"]
    hygiene["Regional Hygiene Station"]
    fire_regional["Regional Fire Brigade HQ"]
  end
  subgraph state["State"]
    forestry["State Forestry Enterprise"]
    state_env["State Environmental Inspectorate"]
    state_police["State Police"]
    river_basin["State River Basin Authority"]
  end
  subgraph company["Companies"]
    power["Electric Distribution Company"]
    telecom["Telecom Operator"]
    rail["Rail Operator"]
    bus["Bus Operator"]
    scooter["Bike & Scooter Share Operator"]
    waste_contractor["Waste Contractor"]
  end
  subgraph private_flag["Private"]
    private["Private property (flag only)"]
  end
  techserv --> roads_maint
  techserv --> sidewalks
  techserv --> traffic_signs
  techserv --> parking
  techserv --> winter
  techserv --> lighting
  techserv --> waste_coll
  techserv --> street_clean
  techserv --> public_toilets
  techserv --> bridges
  techserv --> parks
  parks --> trees
  parks --> playgrounds
  parks --> cemeteries
  techserv --> water_supply
  techserv --> sewer
  techserv --> stormwater
  techserv --> flood
  planning --> bldg_permits
  planning --> bldg_inspection
  environment --> animal
```

## Mapping to `docs/database.md`

| Model-city column | Table.column | Status |
|---|---|---|
| departments.id, name, contact_email, contact_phone | `DEPARTMENT` | exists |
| departments.description + handles + does_not_handle | `DEPARTMENT.description` | exists, flattened by the loader into one routing text (`Handles: ...; Does not handle: ...`) |
| people.id, department_id, name, email | `USER` | exists |
| category_owner.csv | none | **gap**: the README says routing is learned (problem-type to owner knowledge base). This file is ground truth for evaluating routing and for seeding that map, not a table the app must read. |

### Schema gaps (need a team decision)

- `DEPARTMENT.level` (municipal, regional, state, company, private_flag), needed to show "not ours, rerouted to a state body or company".
- `DEPARTMENT.parent_id` for sub-units (Technical Services has 15 children).
- `DEPARTMENT.kind` (ticket, internal_only, pseudo) and `DEPARTMENT.hours`.
- Separate `handles` / `does_not_handle` instead of one description string (better routing prompts and a clean admin form).
- `USER.role_title`, `role_kind`, `job_description`, `can_accept_reject`, `shift`: who may accept or reject a ticket, and who is the router.
- Secondary owner for ambiguous categories (`category_owner.csv`).

## Loading

Optional loader in `app/model_city.py` (touches no existing code). It inserts departments and users with the columns the schema has today and ignores the rest. Idempotent.

```python
from pathlib import Path
from app.db import connect
from app.model_city import load_model_city

conn = connect(Path("data/rouute.db"))
with conn:
    load_model_city(conn, Path("seed/model-city"))
```

Adjust the db path to your `ROUUTE_DATA_DIR`. Load after the schema exists (app start) and before staff sign-in. Departments added this way also satisfy the "Departments" onboarding step.
