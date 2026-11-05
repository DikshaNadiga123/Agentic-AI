import json
import os
import sys
from pathlib import Path

import httpx


BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")
CASES_PATH = Path(__file__).resolve().parents[1] / "eval" / "cases.json"
REQUEST_TIMEOUT = httpx.Timeout(connect=10, read=180, write=30, pool=10)


def actual_items(response: dict) -> list[dict]:
    result = []
    for entry in response["saved"]:
        item = {"type": entry["type"], "value": entry["value"]}
        if entry["unit"]:
            item["unit"] = entry["unit"]
        result.append(item)
    return result


def evaluate_case(client: httpx.Client, case: dict, index: int) -> tuple[str, str]:
    user_response = client.post("/users", json={"name": f"Eval case {index}"})
    user_response.raise_for_status()
    user_id = user_response.json()["id"]
    response = client.post(
        f"/users/{user_id}/messages", json={"message": case["message"]}
    )
    response.raise_for_status()
    body = response.json()
    expected = case["expected"]
    actual = actual_items(body)
    should_reject = case.get("should_reject", False)
    if should_reject:
        return (
            ("fully correct" if not actual and body["rejected"] else "should not have been saved"),
            case["message"],
        )
    actual.sort(key=lambda item: (item["type"], str(item["value"]), item.get("unit", "")))
    expected.sort(key=lambda item: (item["type"], str(item["value"]), item.get("unit", "")))
    if actual == expected:
        return "fully correct", case["message"]
    if not actual:
        return "missed items", case["message"]
    if len(actual) != len(expected) or any(
        item["type"] not in {expected_item["type"] for expected_item in expected}
        for item in actual
    ):
        return "should not have been saved", case["message"]
    return "wrong values", case["message"]


def main() -> int:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    counts = {
        "fully correct": 0,
        "wrong values": 0,
        "missed items": 0,
        "should not have been saved": 0,
    }
    details = []
    with httpx.Client(base_url=BASE_URL, timeout=REQUEST_TIMEOUT) as client:
        for index, case in enumerate(cases, start=1):
            print(f"[{index}/{len(cases)}] Evaluating: {case['message']}", flush=True)
            try:
                category, message = evaluate_case(client, case, index)
            except httpx.TimeoutException:
                print(
                    f"Timed out on case {index}. The API or its AI provider may still be "
                    "processing. Check the server terminal before retrying.",
                    file=sys.stderr,
                )
                return 1
            except httpx.ConnectError:
                print(
                    "Could not connect to the API at "
                    f"{BASE_URL}. Start it in another terminal with "
                    "`python -m uvicorn app.main:app --reload --reload-dir app` "
                    "and leave it running.",
                    file=sys.stderr,
                )
                return 1
            except httpx.HTTPStatusError as error:
                print(
                    f"Case {index} failed with HTTP {error.response.status_code}: "
                    f"{error.response.text}",
                    file=sys.stderr,
                )
                return 1
            counts[category] += 1
            details.append((category, message))

    print("| Result | Count |")
    print("|---|---:|")
    for category, count in counts.items():
        print(f"| {category} | {count} |")
    print("\n| Case result | Message |")
    print("|---|---|")
    for category, message in details:
        print(f"| {category} | {message.replace('|', '\\|')} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
