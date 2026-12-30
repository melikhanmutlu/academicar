"""First-run dashboard: one message and one clear "New Project" action."""
from tests.conftest import register


def test_empty_dashboard_is_minimal_with_new_project_button(client):
    register(client)
    html = client.get("/dashboard").data.decode()
    assert "Create your first project" in html
    assert 'class="lp-btn lp-btn-dark dashboard-empty-cta"' in html
    assert 'href="/projects/new"' in html
    # The old dark panel listed fake demo publications next to real data.
    assert "Mitochondrial morphology atlas" not in html
    assert "Demo publication" not in html


def test_dashboard_lists_projects_in_rows_with_one_new_project_button(client, app):
    register(client)
    client.post("/projects/new", data={"title": "Knee atlas", "project_type": "publication"}, follow_redirects=True)
    html = client.get("/dashboard").data.decode()
    assert html.count('<article class="project-row"') == 1 and "Knee atlas" in html
    # One action in the header; no separate "start a project" band.
    assert html.count("+ New project") == 1 and "Start a new project" not in html
    # A short list needs neither a search field nor "Show all".
    assert 'id="pubSearch"' not in html and 'id="pubShowAll"' not in html
