"""Browser tests for signing in, "Your documents" and the Manage page. Run with: pytest -m browser"""

import ast
import copy
import re
import shutil

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402
from test_ui import ROOT, SECOND, finished, fits, pytestmark, review, upload  # noqa: E402, F401

from app import accounts, rulebook_store  # noqa: E402
from app.config import settings  # noqa: E402

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def with_accounts(isolated, monkeypatch):
    monkeypatch.setattr(settings, "sign_in", True)


def add(email="dana@example.com", name="Dana", is_admin=False):
    """Someone who has already chosen their own password."""
    temporary = accounts.add(email, name, is_admin)
    accounts.change_password(accounts.user_for(accounts.sign_in(email, temporary)), temporary, PASSWORD)


def sign_in(page, email="dana@example.com", password=PASSWORD):
    page.fill("#sign-in-form [name=email]", email)
    page.fill("#sign-in-form [name=password]", password)
    page.click("#sign-in-form button")


def manage(page):
    """Signed in as someone who can manage, on the Manage page."""
    add("boss@example.com", "Bo de Vries", is_admin=True)
    page.reload()
    sign_in(page, "boss@example.com")
    page.click("#manage")
    expect(page.locator("#people li")).to_have_count(1)


def test_first_sign_in_asks_for_an_own_password(page):
    temporary = accounts.add("dana@example.com", "Dana Lee")
    page.reload()
    expect(page.locator("#step-sign-in")).to_be_visible()
    fits(page)
    page.wait_for_function("document.querySelector('.logo').naturalWidth > 0")  # the client's, before signing in
    sign_in(page, password="wrong")
    expect(page.locator("#sign-in-error")).to_contain_text("do not match")
    sign_in(page, password=temporary)
    expect(page.locator("#step-password")).to_be_visible()
    page.fill("[name=new]", PASSWORD)
    page.fill("[name=again]", PASSWORD + "x")
    page.click("#password-form button")
    expect(page.locator("#password-error")).to_contain_text("not the same")
    page.fill("[name=again]", PASSWORD)
    page.click("#password-form button")
    expect(page.locator("#step-upload")).to_be_visible()
    page.set_viewport_size({"width": 1200, "height": 800})
    expect(page.locator("#person")).to_have_text("Dana Lee")
    expect(page.locator("#manage")).to_be_hidden()  # not an admin


def test_signing_out_and_in_returns_to_the_same_document(page, server):
    add()
    page.reload()
    sign_in(page)
    review(page)
    link = page.evaluate("location.hash")
    page.click("#sign-out")
    expect(page.locator("#step-sign-in")).to_be_visible()
    page.goto(f"{server}/{link}")
    sign_in(page)
    expect(page.locator("#step-review")).to_be_visible()


def test_a_session_that_ended_leads_to_the_sign_in_page(page):
    add()
    page.reload()
    sign_in(page)
    expect(page.locator("#person")).to_have_text("Dana")
    accounts.set_disabled(1, True)
    upload(page, SECOND)
    expect(page.locator("#step-sign-in")).to_be_visible()


def test_the_list_opens_downloads_and_forgets(page, old_sample, paged):
    add()
    page.reload()
    sign_in(page)
    expect(page.locator("#no-packets")).to_be_visible()
    finished(page, old_sample)
    page.click("#start-over")
    card = page.locator("#packet-list li")
    expect(card).to_have_count(1)
    expect(card).to_contain_text("Ready")
    page.wait_for_function("document.querySelector('#packet-list img').naturalWidth === 480")  # its first page
    with page.expect_download():
        card.get_by_role("button", name="Download").click()
    card.get_by_role("button", name="Open").click()
    expect(page.locator("#step-output")).to_be_visible()

    shutil.rmtree(settings.jobs_dir)
    page.click("#start-over")
    expect(card).to_contain_text("Files deleted")
    expect(card.locator("a")).to_have_count(0)
    card.get_by_role("button", name="Remove from the list").click()  # nothing to ask: there are no files
    expect(card).to_have_count(0)


def test_a_document_is_deleted_after_asking(page, old_sample):
    add()
    page.reload()
    sign_in(page)
    finished(page, old_sample)
    page.click("#start-over")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    delete = page.locator("#packet-list").get_by_role("button", name="Delete")
    delete.click()
    expect(page.locator("#packet-list li")).to_have_count(1)
    assert "cannot be undone" in asked[0]
    page.once("dialog", lambda d: d.accept())
    delete.click()
    expect(page.locator("#packet-list li")).to_have_count(0)
    expect(page.locator("#no-packets")).to_be_visible()
    expect(page.locator("#upload-status")).to_contain_text("is deleted.")
    assert not list(settings.jobs_dir.iterdir())


def test_one_word_for_a_document_and_the_way_around(page):
    """The code calls a document a packet; people never read that."""
    said = lambda: page.evaluate("document.body.textContent").lower()  # noqa: E731
    add("boss@example.com", "Bo de Vries", is_admin=True)
    page.reload()
    assert "packet" not in page.content().split("</head>")[1].split("<script")[0].lower()
    sign_in(page, "boss@example.com")
    expect(page.get_by_role("link", name="Documents")).to_have_attribute("aria-current", "page")
    assert "packet" not in said()
    review(page)
    assert "packet" not in said()
    page.click("#start-over")
    page.locator("#packet-list").get_by_role("button", name="Review").click()
    expect(page.locator("#step-review")).to_be_visible()
    page.click("#start-over")
    page.click("#manage")
    expect(page.get_by_role("link", name="Manage")).to_have_attribute("aria-current", "page")
    assert "packet" not in said()
    page.get_by_role("link", name="Documents").click()
    expect(page.locator("#step-upload")).to_be_visible()


def test_no_message_says_packet():
    """Texts that reach people from the server: whatever stands between quotes, but not names in the code."""
    texts = [node.value for f in (ROOT / "app").glob("*.py") for tree in [ast.parse(f.read_text())]
             for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
             and node.value not in {ast.get_docstring(n, clean=False) for n in ast.walk(tree)
                                    if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}]
    said = [t for t in texts if re.search(r"\bpackets?\b", t, re.I) and re.search(r"[a-z] [a-z]", t)
            and not re.search(r"SELECT|INSERT|UPDATE|DELETE|CREATE|formatting rulebooks|message left out", t)]
    assert said == []


# ---- managing -----------------------------------------------------------------------------------------

def test_people_are_added_and_managed(page):
    manage(page)
    expect(page.locator("#people")).to_contain_text("Bo de Vries (you)")
    expect(page.locator("#people i")).to_have_text("BV")
    expect(page.locator("#people button")).to_have_count(0)  # nothing to do to yourself

    expect(page.locator("#add-form")).to_be_hidden()
    page.click("#add-open")
    page.fill("#add-form [name=name]", "Lee <b>Ray</b>")
    page.fill("#add-form [name=email]", "lee@example.com")
    fits(page)
    page.click("#add-form button")
    expect(page.locator("#temporary-for")).to_have_text("Lee <b>Ray</b>")
    first = page.locator("#temporary-password").inner_text()
    assert accounts.sign_in("lee@example.com", first)
    lee = page.locator("#people li", has_text="lee@example.com")
    expect(lee).to_contain_text("Has not signed in yet")
    fits(page)

    page.once("dialog", lambda d: d.accept())
    lee.get_by_role("button", name="Reset password").click()
    expect(page.locator("#temporary-password")).not_to_have_text(first)
    lee.get_by_role("button", name="Disable").click()
    expect(lee).to_contain_text("Disabled")
    lee.get_by_role("button", name="Enable").click()
    expect(lee.get_by_role("button", name="Disable")).to_be_visible()

    page.fill("#add-form [name=name]", "Lee")
    page.fill("#add-form [name=email]", "lee@example.com")
    page.click("#add-form button")
    expect(page.locator("#status")).to_contain_text("already has an account")


def test_a_layout_is_shown_as_a_page_named_and_switched_off(page):
    manage(page)
    page.click("[data-pick=layouts]")
    expect(page.locator("#pane-people")).to_be_hidden()
    layout = page.locator("#layouts li")
    expect(layout.locator("svg rect").nth(5)).to_be_attached()  # drawn from its structure
    name, turn = layout.locator(".name"), layout.get_by_role("switch")
    expect(name).to_have_value("Layout 1")
    expect(turn).to_be_checked()
    shown = page.evaluate("document.body.innerText").lower()
    assert "version" not in shown and "ela_prefix" not in shown and "title, text" not in shown

    name.fill("Spelling packet")
    name.press("Enter")
    expect(page.locator("#status")).to_have_text("The name is saved.")
    turn.click()
    expect(page.locator("#status")).to_have_text("Spelling packet is switched off.")
    expect(turn).not_to_be_checked()
    page.reload()  # stays on this side, with what was saved
    expect(name).to_have_value("Spelling packet")
    expect(turn).not_to_be_checked()

    decision = page.locator("#history tr")
    expect(decision).to_be_hidden()  # out of the way until asked for
    page.click("#more summary")
    expect(decision).to_have_count(1)
    expect(decision).to_contain_text("Bo de Vries")
    expect(decision).to_contain_text("Switched off")
    expect(decision).to_contain_text("Spelling packet (version 1)")
    expect(layout.get_by_role("button", name="Earlier versions")).to_have_count(0)  # there is only one
    fits(page)


def test_a_change_that_fails_shows_how_it_really_is(page):
    manage(page)
    page.click("[data-pick=layouts]")
    page.route("**/api/admin/layouts/ela_prefix_spelling", lambda r: r.fulfill(status=500, json={"detail": "Something went wrong."}))
    turn = page.locator("#layouts").get_by_role("switch")
    turn.click()
    expect(page.locator("#status")).to_contain_text("Something went wrong.")
    expect(turn).to_be_checked()


def test_an_admin_goes_back_to_an_earlier_version(page, committed_rulebook):
    newer = copy.deepcopy(committed_rulebook)
    newer.update(version=2, status="draft")
    newer["layout"]["body_font"]["size_pt"] = 14
    rulebook_store.save(newer, settings.rulebooks_dir)
    rulebook_store.promote(newer["rulebook_id"], 2, settings.rulebooks_dir)
    manage(page)
    page.click("[data-pick=layouts]")

    layout, versions = page.locator("#layouts li"), page.locator("#versions tr")
    expect(page.locator("#versions-of")).to_be_hidden()
    layout.get_by_role("button", name="Earlier versions").click()
    expect(page.locator("#versions-title")).to_be_focused()
    expect(versions).to_have_count(2)
    expect(versions.nth(0)).to_contain_text("Version 2 (in use)")
    expect(versions.nth(0).get_by_role("button")).to_have_count(0)
    expect(versions.nth(1)).to_contain_text("Text 12 pt · Margins 1 in (in use now: Text 14 pt · Margins 1 in)")

    versions.nth(1).get_by_role("button", name="Use version 1").click()
    expect(versions.nth(1)).to_contain_text("Version 1 (in use)")
    expect(page.locator("#status")).to_have_text("Layout 1 now uses version 1.")
    expect(page.locator("#history tr").first).to_contain_text("Put in use")

    layout.get_by_role("switch").click()  # then no version is in use
    expect(page.locator("#versions")).not_to_contain_text("(in use)")
    versions.nth(1).get_by_role("button", name="Use version 1").click()
    expect(layout.get_by_role("switch")).to_be_checked()
    fits(page)
