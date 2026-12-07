#!/usr/bin/env python3
"""Exchange a Graph API Explorer user token for a Facebook Page token."""

import os
import sys
import webbrowser

import requests
from dotenv import load_dotenv, set_key

load_dotenv()

ENV_FILE = ".env"
GRAPH = "https://graph.facebook.com"
VERSION = os.getenv("GRAPH_API_VERSION", "v27.0")


def _get_json(response: requests.Response, action: str) -> dict:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not response.ok or "error" in body:
        message = body.get("error", {}).get("message", response.text[:300])
        raise RuntimeError(f"{action} failed: {message}")
    return body


def main() -> None:
    print("=" * 60)
    print(" Facebook Page Token Setup")
    print("=" * 60)
    print("This setup uses Graph API Explorer; it does not use a Facebook URL callback.")
    print("Use the same Meta app whose App ID and App Secret you enter here.\n")

    app_id = input("App ID: ").strip()
    app_secret = input("App Secret: ").strip()
    if not app_id or not app_secret:
        print("App ID and App Secret are required.")
        sys.exit(1)

    print("\nOpening Graph API Explorer…")
    print("Select your app, choose Get User Access Token, and grant these permissions:")
    print("  pages_show_list, pages_read_engagement, pages_manage_posts,")
    print("  pages_manage_engagement")
    print("Then copy the generated USER access token and paste it below.\n")
    webbrowser.open("https://developers.facebook.com/tools/explorer/")
    user_token = input("Paste the Graph API Explorer user access token: ").strip()
    if not user_token:
        print("An access token is required.")
        sys.exit(1)

    print("\nExchanging for a long-lived user token…")
    try:
        exchange = requests.get(
            f"{GRAPH}/{VERSION}/oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": app_id,
                "client_secret": app_secret,
                "fb_exchange_token": user_token,
            },
            timeout=20,
        )
        token_data = _get_json(exchange, "Token exchange")
        long_token = token_data["access_token"]

        print("Loading Pages available to this account…")
        pages_response = requests.get(
            f"{GRAPH}/{VERSION}/me/accounts",
            params={
                "fields": "id,name,access_token,tasks",
                "access_token": long_token,
            },
            timeout=20,
        )
        pages = _get_json(pages_response, "Page lookup").get("data", [])
    except (requests.RequestException, RuntimeError, KeyError) as exc:
        print(f"Could not get Page access: {exc}")
        print("Check that the Explorer used your app and granted all four permissions.")
        sys.exit(1)

    if not pages:
        print("No Pages returned. Check that your account can create content on the Page,")
        print("and that pages_show_list was granted to the selected app.")
        sys.exit(1)

    print("\nPages available:")
    for index, page in enumerate(pages):
        print(f"  [{index}] {page.get('name', '(unnamed)')} (ID: {page['id']})")

    if len(pages) == 1:
        choice = 0
    else:
        try:
            choice = int(input("\nSelect the Page number: ").strip())
            if not 0 <= choice < len(pages):
                raise ValueError
        except ValueError:
            print("Invalid Page selection.")
            sys.exit(1)

    page = pages[choice]
    page_id = page["id"]
    page_token = page.get("access_token")
    if not page_token:
        print("Meta did not return a Page token. Check the Page role and permissions.")
        sys.exit(1)

    set_key(ENV_FILE, "FB_PAGE_ID", page_id)
    set_key(ENV_FILE, "FB_PAGE_ACCESS_TOKEN", page_token)
    set_key(ENV_FILE, "GRAPH_API_VERSION", VERSION)
    print(f"\nSaved Page ID and Page access token for {page.get('name', page_id)} to {ENV_FILE}.")
    print("The token value was not printed. Keep .env private and out of Git.")


if __name__ == "__main__":
    main()
