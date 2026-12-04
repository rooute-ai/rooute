#!/usr/bin/env python3
"""Generate the Auenbrunn model city (seed/model-city/*) from the structured tables below.

Run from the repo root:  python3 demo/scripts/generate-city.py
Everything is fictional. Emails use the reserved domain example.invalid, phones a fake range.
The output is deterministic, so re-running produces identical files.
"""

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "seed" / "model-city"
CITY = "auenbrunn"
DOMAIN = "example.invalid"

# kind: ticket (owns categories) | internal_only (no tickets) | pseudo (router / private flag)
# (id, name, level, parent, kind, description, handles, does_not_handle, hours)
D = [
# ---------------- municipal: office ----------------
("mayor", "Mayor's Office", "municipal", "", "internal_only",
 "Political leadership and chief of staff; final escalation point, never a ticket owner.",
 "", "any citizen ticket (route to the owning unit, or to the Registry if unclear)", "Mon-Fri 08:00-16:00"),
("registry", "Registry (unsorted pile)", "municipal", "", "pseudo",
 "Town hall registry whose clerks act as human routers for every ticket no unit claims.",
 "tickets the AI could not route;tickets rejected by two units;tickets with unclear location or photo;requests that are not a problem report", "", "Mon-Fri 07:30-17:00"),
("finance", "Finance Office", "municipal", "", "internal_only",
 "Budget, invoices and payroll; approves spending, receives no citizen tickets.",
 "", "any citizen ticket;repair cost questions (ask the owning unit)", "Mon-Fri 08:00-15:00"),
("it", "IT Office", "municipal", "", "internal_only",
 "Runs town hall computers, website and accounts, including Rouute staff sign-ins; no citizen tickets.",
 "", "broken public displays or clocks (Technical Services);any physical infrastructure", "Mon-Fri 08:00-16:00"),
("planning", "Planning Office", "municipal", "", "internal_only",
 "Land-use and zoning plans and development strategy; paperwork only, no field issues.",
 "", "unsafe building sites (Building Inspection);accessibility of buildings (Building Permits);road or park damage", "Mon-Fri 08:00-16:00"),
# ---------------- municipal: technical services ----------------
("techserv", "Technical Services", "municipal", "", "ticket",
 "Parent unit of all operational crews; itself keeps small street furniture such as public clocks.",
 "public clocks;broken public clock mechanisms;technical coordination between crews",
 "anything a named crew owns (roads, lighting, waste, parks, drainage);external networks (Electric Distribution, Telecom)", "Mon-Fri 06:30-15:30"),
("roads-maint", "Roads Maintenance", "municipal", "techserv", "ticket",
 "Repairs the carriageway of municipal roads: potholes, cracks, collapses, debris and speed bumps.",
 "potholes;cracked or crumbling road surface;sinkholes and road collapse;debris blocking municipal roads;broken speed bumps",
 "state or regional roads (Regional Road Authority);sidewalks and cycle lanes (Sidewalks & Cycle Paths);snow and ice (Winter Service);road signs and markings (Traffic Signs & Markings);drain grates (Stormwater)", "Mon-Fri 06:30-15:00"),
("sidewalks", "Sidewalks & Cycle Paths", "municipal", "techserv", "ticket",
 "Repairs pavements, paving tiles, curb ramps, public stairs and cycle lanes outside the carriageway.",
 "broken pavement;loose or uneven paving tiles;damaged curb ramps;broken stairs and handrails;damaged bike lanes",
 "road surface for vehicles (Roads Maintenance);vehicles blocking the sidewalk (Municipal Police);snow on sidewalks (Winter Service);overhanging vegetation (Parks & Greenery)", "Mon-Fri 06:30-15:00"),
("traffic-signs", "Traffic Signs & Markings", "municipal", "techserv", "ticket",
 "Keeps traffic lights, traffic signs and painted road markings working and visible.",
 "traffic lights not working;damaged traffic signs;missing traffic signs;faded road markings;faded pedestrian crossings",
 "parking signs and parking lines (Parking Management);rail level-crossing signals (Rail Operator);potholes (Roads Maintenance);street lights (Public Lighting)", "Mon-Fri 06:30-15:00; signal fault line 24h"),
("parking", "Parking Management", "municipal", "techserv", "ticket",
 "Runs paid parking: meters, parking signs and parking-bay lines.",
 "broken parking meters;damaged parking signs;faded parking lines",
 "illegal parking and blocked spaces (Municipal Police);general traffic signs (Traffic Signs & Markings)", "Mon-Fri 07:00-15:00"),
("winter", "Winter Service", "municipal", "techserv", "ticket",
 "Ploughs, grits and clears snow and ice from municipal roads and sidewalks from November to March.",
 "roads not cleared of snow;icy or snow-covered sidewalks;ungritted municipal roads",
 "snow on regional or state roads (Regional Road Authority);pothole or surface repair after winter (Roads Maintenance);private driveways (private property)", "Nov-Mar 24h on rota; Apr-Oct Mon-Fri 08:00-14:00"),
("lighting", "Public Lighting", "municipal", "techserv", "ticket",
 "Owns municipal street, park and underpass lamps, lamp posts and festive lighting.",
 "street lights out;street lights flickering;street lights on during the day;damaged lamp posts;park lighting out;underpass or tunnel lighting out;damaged festive decoration",
 "fallen or exposed power lines (Electric Distribution Company);distribution cabinets (Electric Distribution Company);traffic lights (Traffic Signs & Markings)", "Mon-Fri 07:00-15:30; fault line 24h"),
("waste-coll", "Waste Collection", "municipal", "techserv", "ticket",
 "Empties public bins and clears bulky waste left on public ground.",
 "overflowing public bins;damaged public bins;bulky waste left on street",
 "missed household or container collection (Waste Contractor);illegal dumping investigation (Environment);hazardous waste (State Environmental Inspectorate);street sweeping (Street Cleaning)", "Mon-Fri 06:00-14:00"),
("street-clean", "Street Cleaning", "municipal", "techserv", "ticket",
 "Sweeps and washes streets and squares and removes small hazards from public surfaces.",
 "littered street or square;dog waste;broken glass on paths;abandoned bikes on public ground",
 "overflowing bins (Waste Collection);dead animals (Animal Control);hazardous waste (State Environmental Inspectorate);e-scooters (Bike & Scooter Share Operator)", "Mon-Sat 05:00-14:00"),
("public-toilets", "Public Toilets", "municipal", "techserv", "ticket",
 "Cleans and repairs the municipal public toilets.",
 "clogged public toilets;public toilet closed or damaged",
 "sewer overflow in the street (Regional Water Utility);vandalism on other public buildings (Municipal Property)", "Mon-Sun 07:00-19:00"),
("bridges", "Bridges & Structures", "municipal", "techserv", "ticket",
 "Inspects and repairs municipal bridges, culverts and retaining walls.",
 "damaged municipal bridges;damaged retaining walls",
 "railway bridges (Rail Operator);bridges on regional roads (Regional Road Authority);road surface on a bridge (Roads Maintenance)", "Mon-Fri 07:00-15:30"),
# ---------------- municipal: green ----------------
("parks", "Parks & Greenery", "municipal", "techserv", "ticket",
 "Maintains lawns, flower beds, benches and fences in municipal parks and green strips.",
 "overgrown grass;damaged park benches;damaged park fences;damaged flower beds;overhanging vegetation on paths",
 "tree hazards (Tree Care);playground equipment (Playgrounds & Sports Grounds);invasive plants such as ragweed (Environment);forest land (State Forestry Enterprise)", "Mon-Fri 06:30-15:30"),
("trees", "Tree Care", "municipal", "parks", "ticket",
 "Inspects, prunes and fells municipal trees and clears fallen trunks and branches.",
 "fallen trees;dangerous hanging branches",
 "dead trees in or at the forest (State Forestry Enterprise);grass and benches (Parks & Greenery);trees touching power lines (Electric Distribution Company)", "Mon-Fri 06:30-15:30; storm callout 24h"),
("playgrounds", "Playgrounds & Sports Grounds", "municipal", "parks", "ticket",
 "Inspects and repairs playgrounds and municipal sports grounds.",
 "broken playground equipment;unsafe playground surface",
 "park benches and lawns (Parks & Greenery);school playgrounds (Schools & Kindergartens Facilities)", "Mon-Fri 07:00-15:00"),
("cemeteries", "Cemeteries & Memorials", "municipal", "parks", "ticket",
 "Runs the town cemeteries and looks after war memorials, monuments and statues.",
 "damaged monuments or statues;damaged memorials and gravestones on municipal cemetery land",
 "notice boards (Culture & Library);graffiti on buildings (Municipal Property)", "Mon-Fri 07:00-15:00"),
# ---------------- municipal: water ----------------
("water-supply", "Water Supply", "municipal", "techserv", "ticket",
 "Town waterworks: pressurised drinking-water pipes in the town, hydrants and public fountains.",
 "burst water mains in town pipes;leaking fire hydrants;decorative fountains;drinking fountains",
 "sewage (Sewer);storm water and flooded streets (Stormwater & Flood Protection);regional transmission main and sewage treatment (Regional Water Utility)", "Mon-Fri 07:00-15:30; burst line 24h"),
("sewer", "Sewer", "municipal", "techserv", "ticket",
 "Town sewer network: pipes, manholes and house connections for foul water.",
 "missing manhole covers on sewer lines;sewer blockages;house sewer connections",
 "sewage overflow from the main sewer and treatment plant (Regional Water Utility);storm drains (Stormwater);drinking water pipes (Water Supply)", "Mon-Fri 07:00-15:30"),
("stormwater", "Stormwater", "municipal", "techserv", "ticket",
 "Rain-water drains, gullies, grates and ditches that carry rain off the streets.",
 "clogged storm drains;missing drain grates",
 "foul-water sewage (Sewer);drinking water leaks (Water Supply);flood events (Flood Protection);rivers (State River Basin Authority)", "Mon-Fri 07:00-15:30"),
("flood", "Flood Protection", "municipal", "techserv", "ticket",
 "Plans and runs response to street flooding, pumping and local flood barriers.",
 "flooded streets;standing water after heavy rain",
 "blocked gullies as the cause (Stormwater);river banks and dikes (State River Basin Authority);burst pipes (Water Supply)", "Mon-Fri 07:00-15:30; flood callout 24h"),
# ---------------- municipal: building ----------------
("bldg-permits", "Building Permits", "municipal", "planning", "ticket",
 "Issues building permits and checks accessibility requirements of public buildings.",
 "public building entrances not accessible;permit questions about public buildings",
 "unsafe construction sites (Building Inspection);damage to buildings (Municipal Property)", "Mon-Fri 08:00-16:00"),
("bldg-inspection", "Building Inspection", "municipal", "planning", "ticket",
 "Inspects construction sites and dangerous buildings for safety.",
 "unsafe construction sites;loose facade or falling debris",
 "broken windows and graffiti on municipal buildings (Municipal Property);chimney and heating checks (private matter);road damage next to a site (Roads Maintenance)", "Mon-Fri 07:30-16:00"),
("muni-property", "Municipal Property", "municipal", "", "ticket",
 "Facility management of municipal-owned buildings (town hall, depots, halls).",
 "graffiti on public property;vandalised public property",
 "school and kindergarten buildings (Schools & Kindergartens Facilities);bridges and walls (Bridges & Structures);private buildings (private property)", "Mon-Fri 07:00-15:30"),
("schools-fac", "Schools & Kindergartens Facilities", "municipal", "", "ticket",
 "Caretaking of school and kindergarten buildings and their grounds.",
 "broken windows on public buildings, mainly schools and kindergartens",
 "graffiti and vandalism elsewhere (Municipal Property);public playgrounds (Playgrounds & Sports Grounds)", "Mon-Fri 06:30-15:30"),
("culture", "Culture & Library", "municipal", "", "ticket",
 "Town library, cultural centre and official notice boards.",
 "damaged notice boards;poster columns",
 "monuments (Cemeteries & Memorials);public clocks (Technical Services)", "Mon-Fri 09:00-17:00"),
# ---------------- municipal: safety ----------------
("police", "Municipal Police", "municipal", "", "ticket",
 "Small uniformed municipal order service for parking, noise and public-space rules.",
 "abandoned cars;illegal parking;blocked disabled parking spaces;blocked driveways;blocked sidewalks;noise disturbance",
 "crime and emergencies (State Police);accident wrecks (State Police);fire routes (Volunteer Fire Brigade);e-scooters (Bike & Scooter Share Operator)", "Mon-Sun 07:00-23:00"),
("fire-vol", "Volunteer Fire Brigade", "municipal", "", "ticket",
 "Town volunteer fire brigade: fire access, wasp nests and small technical rescues.",
 "blocked fire access routes;wasp nests in public areas",
 "burning waste complaints (Regional Fire Brigade HQ);hazardous spills (Regional Fire Brigade HQ);pests (Regional Hygiene Station)", "On call 24h"),
("environment", "Environment Office", "municipal", "", "ticket",
 "Municipal environment office for illegal dumping and invasive plants on public land.",
 "illegal dumping;ragweed and invasive plants",
 "hazardous waste (State Environmental Inspectorate);rivers (State River Basin Authority);household collection (Waste Contractor);pests (Regional Hygiene Station)", "Mon-Fri 08:00-15:30"),
("animal", "Animal Control", "municipal", "environment", "ticket",
 "Catches stray dogs and removes dead animals from public ground.",
 "dead animals on road;stray dogs",
 "rats and pests (Regional Hygiene Station);wasp nests (Volunteer Fire Brigade)", "Mon-Fri 07:00-15:30"),
# ---------------- municipal: people ----------------
("social", "Social Services", "municipal", "", "internal_only",
 "Casework for residents in need; works with people, not objects, so it owns no ticket category.",
 "", "any physical infrastructure fault (the owning unit);emergencies (call the emergency number)", "Mon-Fri 08:00-16:00"),
("housing", "Housing Office", "municipal", "", "internal_only",
 "Allocates municipal flats and handles tenant casework; not a field-issue owner.",
 "", "building damage (Municipal Property);unsafe buildings (Building Inspection)", "Mon-Fri 08:00-16:00"),
# ---------------- external ----------------
("road-regional", "Regional Road Authority", "regional", "", "ticket",
 "Owns and maintains regional and state roads through and around the town, including guardrails.",
 "damaged guardrails;potholes, cracks and winter clearing on regional and state roads;signs on regional roads",
 "municipal streets (Roads Maintenance);sidewalks beside regional roads (Sidewalks & Cycle Paths);street lights (Public Lighting)", "Mon-Fri 07:00-15:30; winter 24h"),
("forestry", "State Forestry Enterprise", "state", "", "ticket",
 "State forestry owns the forests and forest roads around the town.",
 "dead trees in forest and at forest edges;fallen trees on forest roads",
 "trees in parks and along town streets (Tree Care);trees on regional roads (Regional Road Authority)", "Mon-Fri 07:00-15:00"),
("power", "Electric Distribution Company", "company", "", "ticket",
 "Company that owns the electricity grid: overhead and buried cables and distribution cabinets.",
 "exposed electrical wires;fallen power lines",
 "street lamps and their feeders (Public Lighting);traffic light faults (Traffic Signs & Markings);telecom cabinets (Telecom Operator)", "Mon-Fri 07:00-17:00; fault line 24h"),
("telecom", "Telecom Operator", "company", "", "ticket",
 "Company that owns telephone and broadband cables and street cabinets.",
 "damaged electrical or telecom street cabinets;dangling telecom cables",
 "power cables and substations (Electric Distribution Company);street lights (Public Lighting)", "Mon-Fri 08:00-17:00"),
("rail", "Rail Operator", "company", "", "ticket",
 "Company that runs the town railway station, tracks and level crossings.",
 "tram or rail track damage;station platform accessibility;level crossing barriers",
 "bus stops (Bus Operator);roads leading to crossings (Roads Maintenance);bridges over rail owned by the town (Bridges & Structures)", "Mon-Fri 07:00-16:00; incident line 24h"),
("bus", "Bus Operator", "company", "", "ticket",
 "Company that runs town and regional buses, stops, shelters and ticket machines.",
 "damaged bus shelters;missing timetables;broken ticket machines;damaged stop signs;broken departure displays;dirty bus shelters",
 "road surface at stops (Roads Maintenance);railway station (Rail Operator);bikes and scooters (Bike & Scooter Share Operator)", "Mon-Fri 06:00-18:00"),
("scooter", "Bike & Scooter Share Operator", "company", "", "ticket",
 "Company that runs rentable bikes and e-scooters and their docking stations.",
 "broken bike-share stations;abandoned bike or e-scooter;e-scooters blocking the sidewalk",
 "privately owned bikes (Street Cleaning);cars (Municipal Police)", "Mon-Sun 08:00-20:00"),
("water-regional", "Regional Water Utility", "regional", "", "ticket",
 "Regional utility that runs the transmission water main and the main sewer and treatment plant.",
 "sewage overflow from the main sewer;sewage smell from the treatment plant",
 "town drinking-water pipes (Water Supply);house sewer connections and manholes (Sewer);storm drains (Stormwater)", "Mon-Fri 07:00-16:00; fault line 24h"),
("waste-contractor", "Waste Contractor", "company", "", "ticket",
 "Private contractor paid to collect household waste and empty recycling containers.",
 "missed waste collection;full recycling containers",
 "public street bins (Waste Collection);illegal dumping (Environment);hazardous waste (State Environmental Inspectorate)", "Mon-Fri 06:00-15:00"),
("state-env", "State Environmental Inspectorate", "state", "", "ticket",
 "State inspectorate for hazardous waste and water or soil pollution.",
 "hazardous waste dumped;polluted rivers or lakes",
 "ordinary litter or bulky waste (Waste Collection);river bank damage (State River Basin Authority)", "Mon-Fri 08:00-15:00"),
("hygiene", "Regional Hygiene Station", "regional", "", "ticket",
 "Regional public-health office that handles pests and public-health hazards.",
 "rats or other pests;public-health hazards from pests",
 "stray dogs and dead animals (Animal Control);wasp nests (Volunteer Fire Brigade)", "Mon-Fri 07:00-15:30"),
("state-police", "State Police", "state", "", "ticket",
 "State police for crime, accidents and wrecked vehicles at accident sites.",
 "wrecked vehicles leaking fluids after an accident;crime and accidents",
 "parking offences (Municipal Police);noise complaints (Municipal Police)", "24h"),
("fire-regional", "Regional Fire Brigade HQ", "regional", "", "ticket",
 "Regional professional fire service for larger fires, smoke and hazardous spills.",
 "burning waste or smoke;hazardous spills",
 "wasp nests and blocked fire routes (Volunteer Fire Brigade);illegal dumping (Environment)", "24h"),
("river-basin", "State River Basin Authority", "state", "", "ticket",
 "State authority for rivers, lakes, banks and dikes.",
 "damaged riverbank or beach;river dikes",
 "storm drains (Stormwater);street flooding (Flood Protection);river pollution (State Environmental Inspectorate)", "Mon-Fri 07:00-15:00"),
("private", "Private property (flag only)", "private_flag", "", "pseudo",
 "Pseudo-owner: the problem is on private land; it is flagged, not worked, and normally closed politely.",
 "problems clearly on private land;private driveways and gardens;private buildings", "", "Not staffed; reviewed by registry staff"),
]

# primary owner (+ optional secondary) per category id
M = {}
def s(ids, p, sec=""):
    for i in ids:
        M[i] = (p, sec)
s([1, 2], "roads-maint", "road-regional"); s([3], "roads-maint", "water-regional"); s([8, 10], "roads-maint")
s([4, 5, 6, 16], "traffic-signs"); s([7], "traffic-signs", "rail"); s([9], "road-regional", "roads-maint")
s([11, 12, 15, 17, 18], "sidewalks"); s([13], "sewer", "water-regional"); s([14], "police", "sidewalks")
s([19], "winter"); s([20, 53, 55, 58, 60], "parks")
s([21, 22, 23, 27, 28, 30], "lighting"); s([24], "lighting", "power"); s([25], "power", "lighting")
s([26], "telecom", "power"); s([29], "power")
s([31, 32, 34], "waste-coll"); s([33], "environment", "waste-coll"); s([35, 40], "waste-contractor", "waste-coll")
s([36, 37, 38], "street-clean"); s([39], "state-env", "environment")
s([41, 46], "stormwater"); s([42], "flood", "stormwater"); s([43, 44], "water-supply", "water-regional")
s([45], "water-regional", "sewer"); s([47, 48], "water-supply"); s([49, 50], "public-toilets")
s([51, 52], "trees"); s([54], "forestry", "trees"); s([56, 57], "playgrounds"); s([59], "environment", "parks")
s([61, 62, 63, 64, 67, 68], "bus"); s([65, 66], "rail"); s([69], "scooter"); s([70], "scooter", "street-clean")
s([71, 72, 73, 79, 95], "police"); s([74, 75, 76], "parking"); s([77], "fire-vol", "police")
s([78], "state-police", "fire-regional"); s([80], "scooter", "police")
s([81, 82], "muni-property"); s([83], "schools-fac", "muni-property"); s([84], "cemeteries", "culture")
s([85], "culture"); s([86], "techserv"); s([87], "bldg-permits", "muni-property")
s([88], "bridges", "rail"); s([89], "bridges"); s([90, 100], "bldg-inspection")
s([91, 92], "animal"); s([93], "hygiene", "animal"); s([94], "fire-vol"); s([96], "fire-regional", "environment")
s([97], "state-env", "environment"); s([98], "river-basin", "flood"); s([99], "winter", "road-regional")

# Roles. Three per department, by archetype: (title suffix, kind, can_accept, shift)
ARCH = {
 "crew": [("Head", "head", "false", "office"), ("Dispatcher", "dispatcher", "true", "office"), ("Crew Lead", "field_lead", "false", "rota")],
 "small": [("Head and Dispatcher", "head", "true", "office"), ("Crew Lead", "field_lead", "false", "rota"), ("Technician", "field_lead", "false", "rota")],
 "inspect": [("Head", "head", "false", "office"), ("Case Handler", "case_handler", "true", "office"), ("Inspector", "inspector", "true", "rota")],
 "ext": [("Director", "head", "false", "office"), ("Dispatcher Line", "dispatcher", "true", "24h"), ("Field Inspector", "inspector", "false", "rota")],
 "internal": [("Head", "head", "false", "office"), ("Case Handler", "case_handler", "true", "office"), ("Officer", "case_handler", "false", "office")],
}
ARCH_OF = {
 "inspect": {"bldg-permits", "bldg-inspection", "environment", "hygiene", "state-env", "river-basin", "forestry", "animal", "cemeteries"},
 "small": {"parking", "public-toilets", "playgrounds", "trees", "bridges", "schools-fac", "culture", "muni-property", "fire-vol", "techserv", "traffic-signs", "flood", "sewer", "stormwater"},
}
def arch(d):
    if d[4] == "internal_only": return "internal"
    if d[2] != "municipal": return "ext"
    for k, v in ARCH_OF.items():
        if d[0] in v: return k
    return "crew"

TEXT = {
 "head": "Leads {n}: sets priorities, approves repair plans and signs off closing of high-pain tickets. Takes tickets escalated from the team, plus anything on {s}. Escalates cross-unit disputes to {up}.",
 "dispatcher": "Works the {n} ticket queue each shift. Accepts tickets about {s}; rejects tickets about {x} with a suggested next owner. Escalates to {head}.",
 "case_handler": "Reviews incoming {n} tickets one by one. Accepts tickets about {s}, rejects tickets about {x} with a suggested next owner and writes the public status note. Escalates to {head}.",
 "field_lead": "Leads the crew that fixes {s}. Takes accepted tickets from the queue, schedules the work and reports plan and due date back. Escalates to {head}.",
 "inspector": "Inspects sites for {n}: verifies {s}, rates pain, effort and cost, and can accept or reject a ticket after inspection (rejects {x}). Escalates to {head}.",
 "human_router": "Reads the unsorted pile of tickets no unit claimed, with photo, notes and earlier rejections. Picks the right owner (unit, company, state body or private-property flag) and assigns it. Escalates to the Chief of Staff in the Mayor's Office.",
}
INTERNAL_TEXT = {
 "head": "Leads {n}, an internal unit that owns no ticket category. Only receives tickets that were rerouted here by mistake, and sends them on. Escalates to {up}.",
 "case_handler": "Checks any ticket that lands in {n} by mistake and rejects it with a suggested next owner (see the unit's boundaries). Handles the unit's own internal requests otherwise. Escalates to {head}.",
}
FIRST = ("Katarina Jakub Lena Matyas Eva Tomas Anna Lukas Petra Milan Sabine Ondrej Zofia Adam Julia David Marta Florian Ivana Gabor Clara Pavel Nina Stefan Hana "
         "Laszlo Barbara Marek Iris Daniel Veronika Bence Theresa Radek Magdalena Michal Simone Attila Dagmar Rudolf Agnes Viktor Elisabeth Josef Monika Peter Alena Kristof "
         "Renata Michael Judit Karel Johanna Tibor Silvia Georg Lucia Andras Birgit Robert Natalia Oskar Dominika Erik Helena Martin Sandra Franz Ludmila Bohdan Mirjam "
         "Zdenek Edith Roman Vera Leopold Tatiana Anton Rosa").split()
LAST = ("Novak Horvat Brandstetter Kovacs Svobodova Dvorak Steiner Gruber Kral Szabo Hofer Prochazka Wisniewska Nemec Moser Varga Kubat Leitner Horak Toth Winkler Benes "
        "Mayer Pichler Vesely Farkas Eder Zeman Aigner Kolar Pospisil Nagy Wagner Cerny Kaczmarek Janda Fuchs Balogh Blaha Haas Kiss Marek Auer Navratil Sedlak Lang Urban "
        "Bauer Fiala Ebner Szilagyi Holub Berger Molnar Krejci Schuster Hruby Papp Lehner Sykora Mazur Weiss Bartos Hartmann Pokorna Zach Egger Dolezal Reiter Simek Hajek").split()

def head_title(d):
    return f"Head of {d[1]}" if d[2] == "municipal" else f"Director of {d[1]}"

def write():
    OUT.mkdir(parents=True, exist_ok=True)
    assert len(D) == 50 and len({d[0] for d in D}) == 50
    assert sorted(M) == list(range(1, 101))
    byid = {d[0]: d for d in D}
    for k, (p, sec) in M.items():
        assert byid[p][4] == "ticket" and (not sec or sec in byid), (k, p, sec)
    for d in D:
        if d[4] == "ticket":
            assert any(p == d[0] for p, _ in M.values()), d[0]
    city = {
        "id": CITY, "name": "Auenbrunn", "fictional": True,
        "note": "Entirely fictional town. Coordinates sit in a sparsely populated real-world area only so maps render; no real municipality, person or company is meant.",
        "country": "fictional Central European state (Republic of Marovia)",
        "population": 10200, "area_km2": 38.5, "timezone": "Europe/Vienna", "locale": "de-AT",
        "centre": {"lat": 48.9000, "lng": 14.9000}, "radius_m": 3500,
        "bounding_box": {"south": 48.8680, "west": 14.8550, "north": 48.9320, "east": 14.9450},
        "boundary_polygon": {"type": "Polygon", "coordinates": [[[14.8600, 48.8800], [14.9000, 48.8700], [14.9400, 48.8850], [14.9440, 48.9200], [14.9000, 48.9310], [14.8650, 48.9250], [14.8560, 48.8800], [14.8600, 48.8800]]]},
        "districts": [
            {"id": "auenbrunn-centre", "name": "Auenbrunn Centre", "type": "town", "population": 6100, "centre": {"lat": 48.9000, "lng": 14.9000}},
            {"id": "oberdorf", "name": "Oberdorf", "type": "village", "population": 2300, "centre": {"lat": 48.9200, "lng": 14.9150}},
            {"id": "seeleiten", "name": "Seeleiten", "type": "village", "population": 1800, "centre": {"lat": 48.8800, "lng": 14.8750}},
        ],
        "email_pattern": f"firstname.lastname@<department_id>.{CITY}.{DOMAIN}",
        "phone_pattern": "+00 555 01xx (fake range)",
    }
    (OUT / "city.json").write_text(json.dumps(city, indent=2) + "\n")
    with (OUT / "departments.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "name", "level", "parent_id", "kind", "description", "handles", "does_not_handle", "contact_email", "contact_phone", "hours"])
        for i, d in enumerate(D, 1):
            w.writerow([d[0], d[1], d[2], d[3], d[4], d[5], d[6], d[7], f"team@{d[0]}.{CITY}.{DOMAIN}", f"+00 555 01{i:02d}", d[8]])
    n = 0
    with (OUT / "people.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "department_id", "name", "email", "role_title", "role_kind", "job_description", "can_accept_reject", "shift"])
        for d in D:
            if d[4] == "pseudo":
                roles = [("Human Router", "human_router", "true", "office"), ("Human Router", "human_router", "true", "office"), ("Human Router (late shift)", "human_router", "true", "rota")]
                if d[0] == "private":
                    roles = [("Private-Property Flag Reviewer", "case_handler", "true", "office")] * 3
            else:
                roles = ARCH[arch(d)]
            parent = byid.get(d[3])
            up = head_title(parent) if parent else "the Chief of Staff in the Mayor's Office"
            hs = d[6].split(";")[0:3] if d[6] else []
            for title, kind, acc, shift in roles:
                n += 1
                fn, ln = FIRST[(n * 7) % len(FIRST)], LAST[(n * 11 + n // len(LAST)) % len(LAST)]
                tmpl = INTERNAL_TEXT.get(kind) if d[4] == "internal_only" else TEXT.get(kind)
                if d[0] == "private":
                    tmpl = "Reviews tickets flagged as private property. Confirms the land is private, closes the ticket politely or forwards it when a public hazard remains. Escalates to the Registry's human routers."
                if tmpl is None:
                    tmpl = TEXT["case_handler"]
                text = tmpl.format(n=d[1], s=", ".join(d[6].split(";")[:3]) or "its own requests", x="; ".join(d[7].split(";")[:2]) or "nothing specific",
                                   up=up, head=head_title(d))
                role = title if kind == "human_router" or d[0] == "private" else f"{title}, {d[1]}"
                w.writerow([f"u{n:03d}", d[0], f"{fn} {ln}", f"{fn.lower()}.{ln.lower()}@{d[0]}.{CITY}.{DOMAIN}", role, kind, text, acc, shift])
    with (OUT / "category_owner.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["category_id", "department_id", "secondary_department_id"])
        for i in range(1, 101):
            w.writerow([i, *M[i]])
    print(f"departments={len(D)} people={n} categories={len(M)}")

if __name__ == "__main__":
    write()
