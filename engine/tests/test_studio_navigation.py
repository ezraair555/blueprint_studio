"""Browser regressions against a temporary Blueprint Studio workspace."""

from __future__ import annotations

import re
import threading
from pathlib import Path
from urllib.parse import quote

import pytest

from blueprint_studio.server import BlueprintStudioServer

playwright = pytest.importorskip("playwright.sync_api", reason="Install Playwright for browser tests")
STUDIO = Path(__file__).resolve().parents[2] / "studio"



@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as pw:
        with pw.chromium.launch() as browser:
            yield browser


@pytest.fixture
def studio(browser, tmp_path, request):
    airflow_enabled = getattr(request, "param", True)
    with BlueprintStudioServer(
        ("127.0.0.1", 0), studio_dir=STUDIO, workspace_dir=tmp_path,
        auth_token="navigation-test-token", airflow_enabled=airflow_enabled,
    ) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        errors = []
        context = browser.new_context(viewport={"width": 1440, "height": 1000})
        try:
            url = f"http://127.0.0.1:{server.server_port}/"
            assert context.request.get(url + "?token=" + server.auth_token).ok
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            yield page, url
            assert not errors
        finally:
            context.close()
            server.shutdown()
            thread.join(timeout=5)


def expect_workspace(page, workspace):
    playwright.expect(page.locator("section.ws:not(.hidden)")).to_have_count(1)
    playwright.expect(page.locator(f"#ws-{workspace}")).to_be_visible()
    playwright.expect(page.locator(".ws-tab[aria-current=page]")).to_have_attribute("data-ws", workspace)
    playwright.expect(page).to_have_url(re.compile(r"#ws-" + workspace + r"(?:/[^/]+)?$"))


def click_tab(page, workspace):
    page.locator(f'.ws-tab[data-ws="{workspace}"]').click()
    expect_workspace(page, workspace)


def test_back_forward_across_all_workspaces_without_reloading(studio):
    page, url = studio
    page.goto(url)
    page.wait_for_function("() => BP.state.engine.online")
    expect_workspace(page, "workbench")
    page.evaluate("window.navigationTestDoc = BP.state.doc")
    trail = ["design", "flow", "themes", "blueprint", "airflow"]
    for destination in trail:
        click_tab(page, destination)
    count = page.evaluate("history.length")
    click_tab(page, "airflow")
    assert page.evaluate("history.length") == count

    for destination in reversed(["workbench", *trail[:-1]]):
        page.go_back()
        expect_workspace(page, destination)
    for destination in trail:
        page.go_forward()
        expect_workspace(page, destination)
    assert page.evaluate("BP.state.doc === window.navigationTestDoc")
    assert page.evaluate("history.length") == count


def test_report_pages_and_in_app_handoff_keep_edits(studio):
    page, url = studio
    page.goto(url + "#ws-design")
    expect_workspace(page, "design")
    active_page = page.locator(".page-row.active")
    first = active_page.get_attribute("data-pg")
    page.locator("#btn-add-page").click()
    second = active_page.get_attribute("data-pg")
    assert second and second != first
    page.once("dialog", lambda dialog: dialog.accept("Navigation draft"))
    active_page.dblclick()
    playwright.expect(active_page).to_contain_text("Navigation draft")
    page.locator(f'.page-row[data-pg="{first}"]').click()
    playwright.expect(active_page).to_have_attribute("data-pg", first)

    # The canvas binding jump and the tabs share the same history and project.
    page.evaluate("BP.app.openDataset('division_scorecard')")
    expect_workspace(page, "flow")
    assert page.evaluate("BP.state.ui.flowSel") == "p5"
    page.go_back()
    expect_workspace(page, "design")
    playwright.expect(active_page).to_have_attribute("data-pg", first)
    page.go_back()
    playwright.expect(active_page).to_have_attribute("data-pg", second)
    playwright.expect(active_page).to_contain_text("Navigation draft")
    page.go_forward()
    playwright.expect(active_page).to_have_attribute("data-pg", first)
    page.go_forward()
    expect_workspace(page, "flow")
    assert page.evaluate("BP.state.ui.flowSel") == "p5"

    page.wait_for_function("""id => {
        const saved = JSON.parse(localStorage.getItem('blueprint_studio_v2'));
        return saved?.doc.pages.some(p => p.id === id && p.name === 'Navigation draft');
    }""", arg=second)
    page.goto(url + "#ws-design/" + quote(second, safe=""))
    playwright.expect(active_page).to_have_attribute("data-pg", second)
    page.reload()
    expect_workspace(page, "design")
    playwright.expect(active_page).to_have_attribute("data-pg", second)
    playwright.expect(active_page).to_contain_text("Navigation draft")

    # A deleted page in older history must not show a blank editor.
    page.locator(f'.page-row[data-pg="{first}"]').click()
    page.locator(f'.page-row[data-pg="{second}"]').click()
    active_page.click(button="right")
    page.get_by_text("Delete page", exact=True).click()
    playwright.expect(active_page).to_have_attribute("data-pg", first)
    page.go_back()
    expect_workspace(page, "design")
    playwright.expect(active_page).to_have_attribute("data-pg", first)
    page.goto(url + "#ws-design/missing-page")
    playwright.expect(page).to_have_url(url + "#ws-design/" + quote(first, safe=""))


def test_bound_dataset_round_trip(studio):
    page, url = studio
    page.goto(url + "#ws-design")
    expect_workspace(page, "design")
    page.locator('[data-bind-dataset="division_scorecard"]').first.click()
    expect_workspace(page, "flow")
    layer = page.locator("#flow-inspector [data-bind-layer]").first
    node_id = layer.get_attribute("data-bind-layer")
    page_id = layer.get_attribute("data-bind-page")
    layer.click()
    expect_workspace(page, "design")
    playwright.expect(page.locator(".page-row.active")).to_have_attribute("data-pg", page_id)
    assert page.evaluate("BP.state.ui.selection") == [node_id]
    page.go_back()
    expect_workspace(page, "flow")
    assert page.evaluate("BP.state.ui.flowSel") == "p5"
    page.go_forward()
    expect_workspace(page, "design")
    playwright.expect(page.locator(".page-row.active")).to_have_attribute("data-pg", page_id)


@pytest.mark.parametrize("studio", [False], indirect=True)
def test_disabled_airflow_redirect_never_traps_back_button(studio):
    page, url = studio
    page.goto(url + "#ws-airflow")
    page.wait_for_function("() => BP.state.engine.online && BP.state.engine.airflowEnabled === false")
    expect_workspace(page, "workbench")
    playwright.expect(page.locator('.ws-tab[data-ws="airflow"]')).to_be_hidden()
    count = page.evaluate("history.length")
    click_tab(page, "design")
    page.go_back()
    expect_workspace(page, "workbench")
    assert page.evaluate("history.length") == count + 1
    page.go_forward()
    expect_workspace(page, "design")
    page.goto(url + "#ws-invalid")
    expect_workspace(page, "workbench")
