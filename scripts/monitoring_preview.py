"""Open provisioned Grafana in a real browser and save an authenticated screenshot."""

import argparse
import json
from pathlib import Path

from dotenv import dotenv_values
from playwright.sync_api import sync_playwright


def main(args):
    values = dotenv_values(args.env_file)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel or None)
        page = browser.new_page(viewport={"width": 1800, "height": 1700})
        page.on("pageerror", lambda error: errors.append(str(error)))

        def inspect(response):
            if "/api/ds/query" in response.url:
                if response.status >= 400:
                    errors.append(f"Datasource HTTP {response.status}")
                else:
                    data = response.json()
                    errors.extend(
                        result["error"]
                        for result in data.get("results", {}).values()
                        if result.get("error")
                    )

        page.on("response", inspect)
        page.goto(f"http://localhost:{values['GRAFANA_PORT']}/login")
        page.get_by_placeholder("email or username").fill(values["GRAFANA_USER"])
        page.get_by_placeholder("password", exact=True).fill(values["GRAFANA_PASSWORD"])
        with page.expect_response(
            lambda response: response.url.endswith("/login") and response.request.method == "POST"
        ) as logged:
            page.get_by_role("button", name="Log in", exact=True).click()
        assert logged.value.status == 200, "Grafana login failed"
        page.wait_for_url(lambda url: "/login" not in url, timeout=30000)
        page.goto(f"http://localhost:{values['GRAFANA_PORT']}/d/rddh-overview?orgId=1&kiosk")
        page.get_by_text("Healthy application exporters", exact=True).wait_for()
        page.wait_for_timeout(12000)
        page.screenshot(path=str(output / "grafana.png"), full_page=True)
        browser.close()
    result = {"javascript_and_datasource_errors": errors, "screenshot": "grafana.png"}
    (output / "grafana-browser.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    assert not errors, errors
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.staging")
    parser.add_argument("--output", default="reports/lab4")
    parser.add_argument("--channel", default="")
    main(parser.parse_args())
