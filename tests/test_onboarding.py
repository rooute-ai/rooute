import re

from tests.conftest import make_jpeg

PASSWORD = "test-password-123"
DESC = "Street lights, lamp posts and the electrical cabinets that power them."


def login(client):
    r = client.post("/admin/login", data={"password": PASSWORD}, follow_redirects=False)
    assert r.status_code == 303


def add_department(client, name="Public lighting", email="light@city.example", phone="", desc=DESC):
    return client.post("/admin/setup/departments",
                       data={"name": name, "contact_email": email, "contact_phone": phone,
                             "description": desc}, follow_redirects=False)


def test_seed_catalogue_is_loaded_on_start(client):
    login(client)
    page = client.get("/admin/setup/catalogue").text
    assert "Roads &amp; traffic" in page or "Roads & traffic" in page
    assert "Pothole" in page


def test_admin_is_sent_to_setup_until_onboarded(client):
    login(client)
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/setup"


def test_setup_pages_require_admin(client):
    r = client.get("/admin/setup/departments", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin"


def test_setup_has_three_steps_and_no_area(client):
    login(client)
    page = client.get("/admin/setup").text
    assert "Departments" in page and "Problem types" in page and "Review" in page
    assert "/admin/setup/area" not in page
    assert client.get("/admin/setup/area", follow_redirects=False).status_code == 404


def test_department_needs_contact_and_description(client):
    login(client)
    r = add_department(client, email="", phone="", desc="short")
    assert r.status_code == 400
    assert "shared inbox or a shared phone line" in r.text
    assert "at least 20 characters" in r.text


def test_finish_blocked_without_departments(client):
    login(client)
    r = client.post("/admin/setup/finish", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/setup/review"
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/setup"


def test_full_onboarding_flow(client):
    login(client)
    assert add_department(client, "Public lighting", "light@city.example").status_code == 303
    assert add_department(client, "Waste office", "waste@city.example",
                          desc="Bins, illegal dumping and cleaning of public spaces.").status_code == 303
    review = client.get("/admin/setup/review").text
    assert "Public lighting" in review and "Waste office" in review
    assert client.post("/admin/setup/finish", follow_redirects=False).status_code == 303
    assert "Dash" in client.get("/admin").text


def test_reports_are_accepted_from_anywhere(client):
    # No area rule exists in docs/database.md, so submission does not check location bounds.
    r = client.post("/report", data={"lat": "51.5074", "lng": "-0.1278", "accuracy": "10", "notes": "x"},
                    files={"photo": ("p.jpg", make_jpeg(), "image/jpeg")}, follow_redirects=False)
    assert r.status_code == 303


def test_deleting_a_department(client):
    login(client)
    add_department(client, "Temp", "temp@city.example")
    dept_list = client.get("/admin/setup/departments").text
    dept_id = re.search(r'/admin/setup/departments/([0-9a-f-]+)/delete', dept_list).group(1)
    assert client.post(f"/admin/setup/departments/{dept_id}/delete", follow_redirects=False).status_code == 303
    assert "Temp" not in client.get("/admin/setup/departments").text


def test_edit_department(client):
    login(client)
    add_department(client, "Lighting", "light@city.example")
    import re
    dept_id = re.search(r'/admin/setup/departments/([0-9a-f-]+)/edit', client.get("/admin/setup/departments").text).group(1)
    assert client.get(f"/admin/setup/departments/{dept_id}/edit").status_code == 200
    bad = client.post(f"/admin/setup/departments/{dept_id}/edit",
                      data={"name": "Lighting", "contact_email": "", "contact_phone": "", "description": DESC})
    assert bad.status_code == 400 and "shared inbox" in bad.text
    ok = client.post(f"/admin/setup/departments/{dept_id}/edit",
                     data={"name": "Public lighting", "contact_email": "light@city.example",
                           "contact_phone": "", "description": DESC}, follow_redirects=False)
    assert ok.status_code == 303
    assert "Public lighting" in client.get("/admin/setup/departments").text
