#!/usr/bin/env python3
import argparse
import json

import requests


class OsagmClient:
    def __init__(self, base_url="http://localhost:3000", api_key=None):
        self.base_url = base_url.rstrip("/")
        self.headers = {"Content-Type": "application/json"}
        if api_key:
            self.headers["Authorization"] = f"Bearer {api_key}"

    def runtime(self, query, context=None, options=None):
        payload = {"query": query}
        if context:
            payload["context"] = context
        if options:
            payload["options"] = options
        response = requests.post(f"{self.base_url}/api/osagm/runtime", headers=self.headers, json=payload)
        response.raise_for_status()
        return response.json()

    def get_cards(self, domain=None):
        url = f"{self.base_url}/api/osagm/cards"
        if domain:
            url += f"?domain={domain}"
        response = requests.get(url, headers=self.headers)
        response.raise_for_status()
        return response.json()

    def get_card(self, card_id):
        response = requests.get(f"{self.base_url}/api/osagm/card/{card_id}", headers=self.headers)
        response.raise_for_status()
        return response.json()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="OSA-GODMODE v3.0 - Python Client")
    parser.add_argument("--base-url", default="http://localhost:3000")
    parser.add_argument("--api-key", default=None)
    subparsers = parser.add_subparsers(dest="command")
    runtime_parser = subparsers.add_parser("runtime", help="Wywołaj OSA-GODMODE")
    runtime_parser.add_argument("query")
    runtime_parser.add_argument("--context", default=None)
    cards_parser = subparsers.add_parser("cards", help="Pobierz karty")
    cards_parser.add_argument("--domain", default=None)
    card_parser = subparsers.add_parser("card", help="Pobierz kartę")
    card_parser.add_argument("id")
    args = parser.parse_args()
    client = OsagmClient(base_url=args.base_url, api_key=args.api_key)
    if args.command == "runtime":
        context = json.loads(args.context) if args.context else None
        print(json.dumps(client.runtime(args.query, context), indent=2, ensure_ascii=False))
    elif args.command == "cards":
        print(json.dumps(client.get_cards(args.domain), indent=2, ensure_ascii=False))
    elif args.command == "card":
        print(json.dumps(client.get_card(args.id), indent=2, ensure_ascii=False))
    else:
        parser.print_help()
