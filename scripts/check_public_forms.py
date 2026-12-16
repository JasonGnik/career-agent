"""Read public Greenhouse postings, disconnect, then check synthetic contact fields in Chromium."""
import argparse
import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

from career_agent.ats_drafting import draft_form
from career_agent.ats_filler import equivalent, fill_fields, wait_for_greenhouse_controls
from career_agent.ats_schema import parse_posting
from career_agent.deck_greenhouse import read_deck_form


def check(browser, url, output):
    posting = parse_posting(url)
    if not posting or posting.ats != "greenhouse":
        raise ValueError("Use a public Greenhouse job board URL")
    form = read_deck_form(posting)
    profile = dict(first_name="Nova", last_name="Example", email="nova@example.com",
                   phone="+12025550142")
    draft = draft_form(form, profile, {})
    context = browser.new_context(service_workers="block")
    context.route("**/*", lambda route: route.continue_() if route.request.method == "GET"
                  else route.abort())
    context.route_web_socket("**/*", lambda socket: socket.close())
    page = context.new_page()
    page.set_default_timeout(5000)
    try:
        page.goto(form.apply_url, wait_until="load", timeout=30000)
        page.locator("#first_name").wait_for()
        wait_for_greenhouse_controls(page)
        context.set_offline(True)
        context.route("**/*", lambda route: route.abort())
        result = fill_fields(page, form, draft, {})
        observed = {key: page.locator("#" + key).input_value() for key in profile}
        page.locator("#first_name").scroll_into_view_if_needed()
        page.screenshot(path=output / (posting.job_id + ".png"))
        print(json.dumps(dict(url=form.apply_url, observed=observed, **result)))
        for key, value in profile.items():
            field = next(f for f in form.fields if f.id == key)
            assert key in result['filled_fields'] and equivalent(field, observed[key], value), key
    finally:
        context.close()


if __name__ == "__main__":
    if 'CAREER_ALLOW_SUBMIT' in os.environ or not __debug__:
        raise SystemExit("Run with submission disabled and assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("urls", nargs="+")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for url in args.urls:
            check(browser, url, args.output)
        browser.close()
