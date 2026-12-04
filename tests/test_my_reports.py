"""My reports: each report shows its current status and a version that changes when it does."""

import re

from tests.conftest import make_jpeg

FORM = {"lat": "50.0755", "lng": "14.4378", "accuracy": "12", "notes": "Broken lamp"}


def submit(client):
    r = client.post("/report", data=FORM,
                    files={"photo": ("p.jpg", make_jpeg(), "image/jpeg")}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"].split("/r/")[1]


def test_my_reports_shows_status_and_version(client):
    rid = submit(client)
    html = client.get("/my").text
    assert f'data-id="{rid}"' in html
    assert "Looking for an owner" in html
    assert re.search(rf'data-id="{rid}" data-version="[0-9a-f]{{16}}"', html)


def test_tracker_page_carries_the_version_it_showed(client):
    rid = submit(client)
    my = client.get("/my").text
    version = re.search(rf'data-id="{rid}" data-version="([0-9a-f]+)"', my).group(1)
    tracker = client.get(f"/r/{rid}").text
    assert f'data-id="{rid}"' in tracker and f'data-version="{version}"' in tracker


def test_other_devices_reports_are_not_listed(client):
    rid = submit(client)
    client.cookies.clear()
    assert f'data-id="{rid}"' not in client.get("/my").text
