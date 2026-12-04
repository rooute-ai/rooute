#!/usr/bin/env python3
"""Seed 50 realistic demo issues (Barcelona) through a running instance's public POST /report.

    python3 scripts/seed_demo_issues.py --base-url https://example.org [--delay 1.5]
    python3 scripts/seed_demo_issues.py --dry-run

Stdlib only. 303 = accepted. Deterministic (fixed RNG seed). 8 clusters of near-duplicate
reports (within ~20 m) account for 30 of the 50 reports; 3 repeat citizens (tags A, B, C).
"""

from __future__ import annotations

import argparse
import math
import random
import time
import urllib.error
import urllib.request
import uuid

BBOX = {"south": 41.36, "north": 41.43, "west": 2.11, "east": 2.21}
SEED = 20261204

# (lat, lng, [notes]); a note is a str or (str, repeat-citizen tag)
CLUSTERS = [
    (41.3967, 2.1763, [  # pothole, Eixample
        "Big pothole on Carrer d'Aragó right at the corner with Passeig de Sant Joan, bikes swerve into the traffic to avoid it.",
        ("Pothole Aragó / Passeig de Sant Joan. My scooter wheel almost got stuck, please fix before someone falls.", "A"),
        "Hay un bache enorme en la calle Aragó con Passeig de Sant Joan, ya van varios coches que se dejan la rueda.",
        "Pothole, Aragó street, deep one.",
        "Same pothole as everyone else reports on Aragó near Sant Joan, it is getting bigger after the rain.",
    ]),
    (41.4044, 2.1565, [  # street lamp, Gràcia
        "The street lamp on Carrer de Verdi in Gràcia has been out for two weeks, the whole stretch is pitch dark at night.",
        "Farola apagada en Verdi, Gràcia. Da bastante miedo volver a casa de noche por aquí.",
        ("Streetlight broken Carrer de Verdi near the cinema, flickers then dies. Please fix.", "B"),
        "El fanal del carrer de Verdi no funciona des de fa dies, tot el tram és fosc.",
    ]),
    (41.3807, 2.1676, [  # bins, Raval
        "Bins overflowing on Carrer del Carme in the Raval, bags piled up on the pavement and rats at night.",
        "Los contenedores de Carme están desbordados, hay bolsas por toda la acera y huele fatal.",
        "Overflowing rubbish containers, Carrer del Carme. Nobody collected since the weekend.",
        ("Els contenidors del carrer del Carme són plens i hi ha escombraries pel terra, si us plau passeu a buidar-los.", "C"),
    ]),
    (41.4003, 2.2023, [  # water leak, Poblenou
        "Water is gushing out of the pavement on Carrer de Pere IV in Poblenou, a small river down the street.",
        "Fuga de agua en Pere IV, Poblenou, sale agua de una tapa en la acera desde esta mañana.",
        ("Burst pipe or leak on Pere IV near the Rambla del Poblenou, water running constantly, wasting a ton.", "A"),
        "Leak, Pere IV Poblenou, lots of water.",
    ]),
    (41.3755, 2.1348, [  # fallen branch, Sants
        "Large tree branch fell across the pavement on Carrer de Sants after last night's wind, blocking pushchairs and wheelchairs.",
        "Una rama enorme ha caído en la calle Sants y bloquea media acera.",
        "Fallen branch Carrer de Sants by the market, someone should cut it up and take it away.",
        "Branch down on Sants street, blocking the footpath.",
    ]),
    (41.4136, 2.1527, [  # broken bench near Park Güell
        "The wooden bench near the Park Güell entrance on Carrer d'Olot is broken, two slats missing, elderly people cannot sit.",
        ("Banc trencat al carrer d'Olot, a prop del Park Güell. Falten llistons i és perillós.", "B"),
        "Broken bench Carrer d'Olot, Park Güell area, sharp splinters.",
    ]),
    (41.4280, 2.1890, [  # blocked drain, Sant Andreu
        "Storm drain blocked with leaves on Carrer de Garcilaso in Sant Andreu, every rain makes a huge puddle across the road.",
        "Der Gully in der Garcilaso-Straße in Sant Andreu ist verstopft, bei Regen steht das Wasser knöcheltief.",
        "Embornal tapat al carrer Garcilaso, s'acumula l'aigua quan plou.",
    ]),
    (41.3910, 2.1650, [  # traffic light, Gran Via / Pg de Gràcia
        "Pedestrian traffic light at Gran Via and Passeig de Gràcia stuck on red, nobody knows when to cross, dangerous.",
        "El semáforo de peatones de Gran Via con Passeig de Gràcia no cambia a verde.",
        ("Traffic light not working at Gran Via / Passeig de Gràcia, cars ignoring it, close call this morning.", "C"),
    ]),
]

SINGLES = [
    (41.3779, 2.1894, "Dog poo everywhere along Passeig de Joan de Borbó in Barceloneta, owners never pick it up."),
    (41.4250, 2.1640, "Playground in Horta has a snapped swing chain and a cracked slide, kids keep playing on it anyway."),
    (41.3809, 2.1735, "Bus stop shelter on La Rambla has a smashed glass panel, glass all over the pavement."),
    (41.3939, 2.1503, "Illegal dumping: an old mattress and a fridge left beside the containers on Avinguda Diagonal near Francesc Macià.", "A"),
    (41.4185, 2.1740, "Loud music and shouting from the bar terrace on Carrer de Verdi every night till 3am, we cannot sleep."),
    (41.4072, 2.1744, "Abandoned car with flat tyres and no plates has been parked on Carrer de Sant Antoni Maria Claret for months."),
    (41.3881, 2.1589, "Road sign on Carrer de Mallorca is bent over by a truck and now points at the ground."),
    (41.3994, 2.1479, "Graffiti all over the shutters and wall on Carrer de Balmes, offensive tags.", "B"),
    (41.3733, 2.1573, "Dead pigeon and what looks like a dead cat next to Montjuïc cable car station path."),
    (41.4296, 2.1779, "Streetlight pole on Passeig de Fabra i Puig is leaning badly, looks like it could fall on the bike lane."),
    (41.3952, 2.1996, "Flooded underpass near Glòries after the storm, water still ankle deep two days later."),
    (41.3856, 2.1637, "Pavement tiles loose on Carrer de Pelai, I tripped yesterday and sprained my ankle.", "C"),
    (41.3989, 2.1233, "Zebra crossing paint completely gone outside the school in Les Corts, kids cross there every morning."),
    (41.4097, 2.1887, "Ice on the steps by Sagrada Família metro in the early morning, very slippery for pensioners.", "A"),
    # vague
    (41.4020, 2.1810, "something is broken here"),
    (41.3845, 2.1790, "bad"),
    (41.4110, 2.1605, "Please come and look, it is a mess near the corner."),
    # private property
    (41.4050, 2.1470, "The hedge in my neighbour's private garden on Carrer de Muntaner is overgrown and hangs over my fence."),
    (41.3921, 2.1535, "Broken doorbell and cracked tiles inside the courtyard of our private apartment building on Carrer de Provença, the landlord ignores it."),
    # junk
    (41.3865, 2.1740, "my cat is secretly the mayor and demands a statue made of cheese lol"),
]


def build_issues() -> list[dict]:
    rng = random.Random(SEED)
    tags: dict[str, str] = {}
    out: list[dict] = []

    def citizen(tag: str | None) -> str:
        new = str(uuid.UUID(int=rng.getrandbits(128), version=4))
        return tags.setdefault(tag, new) if tag else new

    for lat, lng, notes in CLUSTERS:
        for n in notes:
            text, tag = (n, None) if isinstance(n, str) else n
            out.append({"lat": round(lat + rng.uniform(-5e-5, 5e-5), 6),
                        "lng": round(lng + rng.uniform(-7e-5, 7e-5), 6),
                        "accuracy": rng.randint(5, 20), "notes": text,
                        "citizen": citizen(tag), "cluster": (lat, lng)})
    for s in SINGLES:
        lat, lng, text = s[:3]
        tag = s[3] if len(s) > 3 else None
        out.append({"lat": round(lat + rng.uniform(-3e-5, 3e-5), 6),
                    "lng": round(lng + rng.uniform(-4e-5, 4e-5), 6),
                    "accuracy": rng.randint(5, 25), "notes": text,
                    "citizen": citizen(tag), "cluster": None})
    rng.shuffle(out)
    return out


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    dlat = (a[0] - b[0]) * 111_320
    dlng = (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0]))
    return math.hypot(dlat, dlng)


def multipart(fields: dict[str, str]) -> tuple[bytes, str]:
    boundary = "----rouuteseed" + uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
             for k, v in fields.items()]
    return ("".join(parts) + f"--{boundary}--\r\n").encode(), f"multipart/form-data; boundary={boundary}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def post(base_url: str, issue: dict) -> int:
    body, ctype = multipart({"lat": str(issue["lat"]), "lng": str(issue["lng"]),
                             "accuracy": str(issue["accuracy"]), "notes": issue["notes"]})
    req = urllib.request.Request(base_url.rstrip("/") + "/report", data=body, method="POST", headers={
        "Content-Type": ctype, "Cookie": f"rouute_citizen={issue['citizen']}",
        "User-Agent": "rouute-seed-demo-issues/1"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=60) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url")
    ap.add_argument("--delay", type=float, default=1.5)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    issues = build_issues()
    if args.dry_run:
        print(f"{'#':>2} {'lat':>9} {'lng':>8} {'acc':>3} {'cit':8} {'w':>2}  notes")
        for i, it in enumerate(issues, 1):
            print(f"{i:>2} {it['lat']:9.6f} {it['lng']:8.6f} {it['accuracy']:>3} {it['citizen'][:8]} "
                  f"{len(it['notes'].split()):>2}  {it['notes']}")
        return
    if not args.base_url:
        ap.error("--base-url is required unless --dry-run")
    results: dict[int, int] = {}
    for i, it in enumerate(issues, 1):
        code = post(args.base_url, it)
        results[code] = results.get(code, 0) + 1
        print(f"{i:>2}/{len(issues)} HTTP {code}")
        time.sleep(args.delay)
    print("Summary:", ", ".join(f"{c}: {n}" for c, n in sorted(results.items())), "(303 = ok)")


if __name__ == "__main__":
    main()
