import base64
import csv
import sys
import argparse
import getpass
import time
import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
import requests

API_BASE_URL = "https://public-api.drata.com/public/v2"

RENEWAL_MAPPING = {
    "1 month": "ONE_MONTH",
    "2 month": "TWO_MONTHS",
    "3 month": "THREE_MONTHS",
    "6 month": "SIX_MONTHS",
    "1 year": "ONE_YEAR"
}

SUPPORTED_EXTENSIONS = {
    ".pdf", ".docx", ".odt", ".doc", ".xlsx", ".ods", ".pptx", ".odp",
    ".gif", ".jpg", ".jpeg", ".png", ".json", ".csv", ".md", ".markdown",
    ".txt", ".html", ".log", ".zip", ".msg", ".mp4"
}

# Maps each supported extension to its MIME type for the base64File data URI.
MIME_TYPES: Dict[str, str] = {
    ".pdf":      "application/pdf",
    ".docx":     "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".odt":      "application/vnd.oasis.opendocument.text",
    ".doc":      "application/msword",
    ".xlsx":     "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ods":      "application/vnd.oasis.opendocument.spreadsheet",
    ".pptx":     "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".odp":      "application/vnd.oasis.opendocument.presentation",
    ".gif":      "image/gif",
    ".jpg":      "image/jpeg",
    ".jpeg":     "image/jpeg",
    ".png":      "image/png",
    ".json":     "application/json",
    ".csv":      "text/csv",
    ".md":       "text/markdown",
    ".markdown": "text/markdown",
    ".txt":      "text/plain",
    ".html":     "text/html",
    ".log":      "text/plain",
    ".zip":      "application/zip",
    ".msg":      "application/vnd.ms-outlook",
    ".mp4":      "video/mp4",
}

# Warn if a single file exceeds this size (bytes). 25 MB is a safe ceiling.
FILE_SIZE_WARN_BYTES = 25 * 1024 * 1024


def fetch_paginated_data(url: str, headers: Dict[str, str], params: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Fetch all pages of data from a Drata API endpoint."""
    all_data = []
    current_params = params.copy()

    while True:
        response = requests.get(url, headers=headers, params=current_params)
        response.raise_for_status()

        try:
            data = response.json()
        except requests.exceptions.JSONDecodeError:
            print(f"Failed to decode JSON. Status: {response.status_code}")
            print(f"Response text: {response.text}")
            sys.exit(1)

        all_data.extend(data.get("data", []))

        pagination_info = data.get("pagination", {})
        cursor = pagination_info.get("cursor") or pagination_info.get("nextCursor")
        if not cursor:
            break

        current_params["cursor"] = cursor

    return all_data


def build_controls_map(workspace_id: int, headers: Dict[str, str]) -> Dict[str, int]:
    """Fetch controls and map control code to ID."""
    url = f"{API_BASE_URL}/workspaces/{workspace_id}/controls"
    params = {"size": 500}
    controls_data = fetch_paginated_data(url, headers, params)

    controls_map: Dict[str, int] = {}
    for control in controls_data:
        code = control.get("code")
        c_id = control.get("id")
        if code and c_id:
            controls_map[code.strip()] = c_id

    print(f"Retrieved {len(controls_map)} controls.")
    return controls_map


def build_users_map(workspace_id: int, headers: Dict[str, str]) -> Dict[str, int]:
    """Fetch personnel (with expanded user) and map email (lowercase) to user ID."""
    url = f"{API_BASE_URL}/personnel"
    params = {"size": 500, "expand[]": "user"}

    try:
        personnel_data = fetch_paginated_data(url, headers, params)
    except requests.exceptions.RequestException as err:
        print(f"Failed to fetch /personnel. Aborting. Reason: {err}")
        sys.exit(1)

    users_map: Dict[str, int] = {}
    for record in personnel_data:
        user_obj = record.get("user") or {}
        email = user_obj.get("email")
        u_id = record.get("userId")
        if email and u_id:
            users_map[email.lower().strip()] = u_id

    print(f"Retrieved {len(users_map)} users.")
    return users_map


def parse_date(date_str: str) -> Optional[str]:
    """Parse a date string and return YYYY-MM-DD, or None if unparseable."""
    if not date_str:
        return None
    if len(date_str) >= 10:
        val = date_str[:10]
        try:
            datetime.strptime(val, "%Y-%m-%d")
            return val
        except ValueError:
            pass
    return None


def validate_file(file_path: Path, row_idx: int) -> Optional[str]:
    """Check that a file exists, has a supported extension, and is not too large.
    Returns an error message string if invalid, or None if the file is fine.
    """
    if not file_path.exists():
        return f"File not found: {file_path}"

    ext = file_path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        return (
            f"Unsupported file type '{ext}'. "
            f"Allowed: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    size = file_path.stat().st_size
    if size == 0:
        return f"File is empty: {file_path}"

    if size > FILE_SIZE_WARN_BYTES:
        print(
            f"Warning on row {row_idx}: File '{file_path.name}' is "
            f"{size / (1024 * 1024):.1f} MB. Large files may be rejected by the API."
        )

    return None


def encode_file(file_path: Path) -> str:
    """Read a file from disk and return the base64File JSON string expected by the Drata API.

    The API requires a JSON-serialized object with two keys:
      - base64String: a full data URI (e.g. "data:application/pdf;base64,<bytes>")
      - filename:     the original filename including extension
    """
    ext = file_path.suffix.lower()
    mime_type = MIME_TYPES.get(ext, "application/octet-stream")
    with open(file_path, "rb") as fh:
        raw_b64 = base64.b64encode(fh.read()).decode("utf-8")
    return json.dumps({
        "base64String": f"data:{mime_type};base64,{raw_b64}",
        "filename": file_path.name,
    })


def process_csv_and_validate(
    csv_path: Path,
    controls_map: Dict[str, int],
    users_map: Dict[str, int],
) -> Tuple[List[Dict[str, Any]], bool]:
    """Read CSV, resolve control/user IDs, and pre-validate all file paths."""
    valid_rows: List[Dict[str, Any]] = []
    abort_execution = False

    # Resolve relative file paths from the same directory as the CSV itself
    csv_dir = csv_path.parent

    with open(csv_path, mode="r", encoding="utf-8") as f:
        reader = csv.DictReader(f)

        for row_idx, row in enumerate(reader, start=2):
            raw_controls = row.get("Linked Controls (comma seperated)", "")
            control_codes = [c.strip() for c in raw_controls.split(",") if c.strip()]

            control_ids: List[int] = []
            for code in control_codes:
                if code in controls_map:
                    control_ids.append(controls_map[code])
                else:
                    print(f"Error on row {row_idx}: Unresolved control code '{code}'.")
                    abort_execution = True

            owner_email = row.get("Owner Email (required)", "").strip()
            owner_id: Optional[int] = None
            if owner_email:
                if owner_email.lower() in users_map:
                    owner_id = users_map[owner_email.lower()]
                else:
                    print(f"Warning on row {row_idx}: Unresolved owner email '{owner_email}'.")

            raw_file_path = row.get("Evidence File Path (required)", "").strip()
            resolved_file_path: Optional[Path] = None
            if raw_file_path:
                candidate = Path(raw_file_path).expanduser()
                # If the path is relative, resolve it from the CSV's directory
                if not candidate.is_absolute():
                    candidate = csv_dir / candidate
                resolved_file_path = candidate.resolve()

                file_error = validate_file(resolved_file_path, row_idx)
                if file_error:
                    print(f"Error on row {row_idx}: {file_error}")
                    abort_execution = True
                    resolved_file_path = None

            valid_rows.append({
                "row_number": row_idx,
                "evidence_name": row.get("Evidence Name (required)", ""),
                "description": row.get("Evidence Description (Optional)", ""),
                "implementation_guidance": row.get("Implementation Guidance (Optional)", ""),
                "owner_email": owner_email,
                "owner_id": owner_id,
                "file_path": resolved_file_path,
                "creation_date": row.get("Creation Date (yyyy-mm-dd hh24:mm:ss.000000)", ""),
                "renewal_frequency": row.get("Renewal Frequency (1 month / 2 month / 3 month / 6 month / 1 year)", ""),
                "control_codes": raw_controls,
                "control_ids": control_ids,
            })

    return valid_rows, abort_execution


def build_payload(row_data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[str]]:
    """Build the API payload and assign the row to a bucket.

    Bucket A: evidence with a local file attached.
    Bucket B: empty shell (no file, name-and-controls only).

    Returns (payload, bucket, error_reason).
    """
    name = row_data["evidence_name"]

    if len(name) > 191:
        print(
            f"Warning on row {row_data['row_number']}: Evidence name truncated "
            f"from {len(name)} to 191 chars."
        )
        name = name[:188] + "..."

    payload: Dict[str, Any] = {
        "name": name,
        "controlIds": row_data["control_ids"],
    }

    if row_data["description"]:
        payload["description"] = row_data["description"]

    if row_data["implementation_guidance"]:
        payload["implementationGuidance"] = row_data["implementation_guidance"]

    file_path: Optional[Path] = row_data["file_path"]

    if file_path:
        bucket = "A"

        if not row_data["owner_id"]:
            return None, "A", "File is present but ownerId is missing or unresolved."

        payload["ownerId"] = row_data["owner_id"]

        filed_at = parse_date(row_data["creation_date"])
        if filed_at:
            payload["filedAt"] = filed_at

        freq = row_data["renewal_frequency"]
        if freq and freq in RENEWAL_MAPPING:
            payload["renewalScheduleType"] = RENEWAL_MAPPING[freq]
        else:
            print(
                f"Warning on row {row_data['row_number']}: File is present but renewal "
                f"frequency '{freq}' is missing or unmapped. "
                "API requires renewalScheduleType when a file artifact is provided."
            )

        try:
            payload["base64File"] = encode_file(file_path)
        except OSError as exc:
            return None, "A", f"Could not read file '{file_path}': {exc}"

    else:
        bucket = "B"

    return payload, bucket, None


def send_request_with_retries(
    url: str, headers: Dict[str, str], payload: Dict[str, Any]
) -> Tuple[int, Optional[str], Optional[str]]:
    """Send a POST request with retry logic for 429 and 5xx responses."""
    retries_429 = 3
    retries_5xx = 2

    while True:
        try:
            response = requests.post(url, headers=headers, json=payload)
            status_code = response.status_code

            if status_code in (200, 201):
                response_data = response.json()
                return status_code, str(response_data.get("id", "")), None

            elif status_code == 429:
                if retries_429 > 0:
                    retries_429 -= 1
                    time.sleep(10)
                    continue
                return status_code, None, "Rate limit exceeded after max retries."

            elif 500 <= status_code < 600:
                if retries_5xx > 0:
                    retries_5xx -= 1
                    time.sleep(5)
                    continue
                return status_code, None, f"Server error {status_code} after max retries."

            else:
                return status_code, None, f"HTTP Error: {response.text}"

        except requests.exceptions.RequestException as exc:
            return 0, None, f"Request Exception: {str(exc)}"


def process_creation(
    rows: List[Dict[str, Any]],
    workspace_id: int,
    headers: Dict[str, str],
    dry_run: bool,
    rate_limit: int,
) -> None:
    """Iterate rows, POST each to Drata, and write a results CSV."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    results_path = f"results_{timestamp}.csv"

    total_attempted = 0
    total_succeeded = 0
    total_failed = 0
    bucket_counts = {"A": {"attempted": 0, "succeeded": 0}, "B": {"attempted": 0, "succeeded": 0}}

    post_url = f"{API_BASE_URL}/workspaces/{workspace_id}/evidence-library"

    result_fields = ["row_number", "evidence_name", "control_code", "bucket",
                     "file_name", "http_status", "evidence_id", "error"]

    with open(results_path, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=result_fields)
        writer.writeheader()

        for idx, row in enumerate(rows):
            if idx > 0 and idx % 25 == 0:
                print(f"Processed {idx}/{len(rows)} rows...")

            row_num = row["row_number"]
            ev_name = row["evidence_name"]
            c_codes = row["control_codes"]
            file_name = row["file_path"].name if row["file_path"] else ""

            payload, bucket, payload_err = build_payload(row)

            if not payload:
                writer.writerow({
                    "row_number": row_num,
                    "evidence_name": ev_name,
                    "control_code": c_codes,
                    "bucket": bucket or "Unknown",
                    "file_name": file_name,
                    "http_status": "N/A",
                    "evidence_id": "",
                    "error": payload_err,
                })
                total_attempted += 1
                total_failed += 1
                if bucket:
                    bucket_counts[bucket]["attempted"] += 1
                print(f"Row {row_num} failed validation: {payload_err}")
                continue

            total_attempted += 1
            bucket_counts[bucket]["attempted"] += 1

            if dry_run:
                writer.writerow({
                    "row_number": row_num,
                    "evidence_name": ev_name,
                    "control_code": c_codes,
                    "bucket": bucket,
                    "file_name": file_name,
                    "http_status": "DRY_RUN",
                    "evidence_id": "",
                    "error": "",
                })
                total_succeeded += 1
                bucket_counts[bucket]["succeeded"] += 1
                continue

            try:
                status_code, ev_id, req_err = send_request_with_retries(post_url, headers, payload)
            except Exception as exc:
                status_code, ev_id, req_err = 0, None, f"Unexpected error: {str(exc)}"

            if status_code in (200, 201) and req_err is None:
                writer.writerow({
                    "row_number": row_num,
                    "evidence_name": ev_name,
                    "control_code": c_codes,
                    "bucket": bucket,
                    "file_name": file_name,
                    "http_status": status_code,
                    "evidence_id": ev_id or "",
                    "error": "",
                })
                total_succeeded += 1
                bucket_counts[bucket]["succeeded"] += 1
            else:
                writer.writerow({
                    "row_number": row_num,
                    "evidence_name": ev_name,
                    "control_code": c_codes,
                    "bucket": bucket,
                    "file_name": file_name,
                    "http_status": status_code,
                    "evidence_id": "",
                    "error": req_err,
                })
                total_failed += 1

            if not dry_run and rate_limit > 0:
                time.sleep(rate_limit)

    print(f"\n--- Execution Summary ---")
    print(f"Total rows attempted: {total_attempted}")
    print(f"Total succeeded:      {total_succeeded}")
    print(f"Total failed:         {total_failed}")
    print(f"Bucket A (File) - Attempted: {bucket_counts['A']['attempted']}, Succeeded: {bucket_counts['A']['succeeded']}")
    print(f"Bucket B (No File / Shell) - Attempted: {bucket_counts['B']['attempted']}, Succeeded: {bucket_counts['B']['succeeded']}")
    print(f"Results written to: {results_path}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Upload local files as Evidence items in Drata from a CSV."
    )
    parser.add_argument("--csv", default=None, help="Path to the CSV file")
    parser.add_argument("--api-key", default=None, help="Drata API key (bearer token)")
    parser.add_argument("--workspace-id", default=None, type=int, help="Numeric Drata workspace ID")
    parser.add_argument("--dry-run", action="store_true", help="Log what would be created but make no POST calls")
    parser.add_argument("--rate-limit", type=int, default=2, help="Seconds to sleep between POST calls (default: 2)")

    args = parser.parse_args()

    any_missing = args.csv is None or args.api_key is None or args.workspace_id is None
    if any_missing:
        print()
        print("=" * 50)
        print("  Drata Bulk Evidence File Upload")
        print("=" * 50)
        print()

    if not args.csv:
        csv_path = input("Step 1 - CSV file path: ").strip().strip('"').strip("'")
    else:
        csv_path = args.csv

    if not args.api_key:
        print()
        api_key = getpass.getpass("Step 2 - Paste your Drata API token (hidden): ").strip()
    else:
        api_key = args.api_key

    if not args.workspace_id:
        print()
        try:
            workspace_id = int(input("Step 3 - Workspace ID (number): ").strip())
        except ValueError:
            print("Error: Workspace ID must be a number.")
            sys.exit(1)
    else:
        workspace_id = args.workspace_id

    dry_run = args.dry_run
    if any_missing and not dry_run:
        print()
        answer = input("Step 4 - Run in dry-run mode first? (recommended) [y/N]: ").strip().lower()
        dry_run = answer in ("y", "yes")

    if any_missing:
        print()

    if not Path(csv_path).is_file():
        print(f"Error: CSV file not found at '{csv_path}'")
        sys.exit(1)

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    print("Building control ID map from Drata API...")
    controls_map = build_controls_map(workspace_id, headers)

    print("Building user ID map from Drata API...")
    users_map = build_users_map(workspace_id, headers)

    print("Validating CSV and file paths...")
    valid_rows, abort = process_csv_and_validate(Path(csv_path), controls_map, users_map)

    if abort:
        print("\nFatal validation errors found. Fix the issues above and re-run. No evidence was created.")
        sys.exit(1)

    print(f"Starting evidence upload (dry_run={dry_run}, rate_limit={args.rate_limit}s)...")
    process_creation(valid_rows, workspace_id, headers, dry_run, args.rate_limit)


if __name__ == "__main__":
    main()
