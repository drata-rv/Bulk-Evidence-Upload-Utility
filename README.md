# Drata Bulk Evidence Upload - File Attachment Workflow

This script uploads local files (PDFs, spreadsheets, etc.) directly into Drata as evidence items, linked to their controls.

This is the **file upload variant**. If your evidence lives in SharePoint or another URL-accessible location, use the URL import script instead.

---

## What you will need

- A Mac or Windows computer with Python 3 installed
- Your Drata API token (provided by your admin)
- Your Drata Workspace ID (a number, visible in the Drata URL: `app.drata.com/workspace/4821/...`)
- A completed CSV file (use `evidence-upload-template.csv` as your starting point)
- All evidence files downloaded locally to your computer

---

## Supported file types

`.pdf`, `.docx`, `.odt`, `.doc`, `.xlsx`, `.ods`, `.pptx`, `.odp`, `.gif`, `.jpg`, `.jpeg`, `.png`, `.json`, `.csv`, `.md`, `.markdown`, `.txt`, `.html`, `.log`, `.zip`, `.msg`, `.mp4`

---

## Step 1 — Prepare your CSV

Open `evidence-upload-template.csv` in Excel. It has these columns:

| Column | Required? | Notes |
|--------|-----------|-------|
| `Evidence Name (required)` | Yes | Max 191 characters |
| `Evidence Description (Optional)` | No | Free text |
| `Implementation Guidance (Optional)` | No | Free text |
| `Owner Email (required)` | Yes for file rows | Must match a personnel email in Drata exactly |
| `Evidence File Path (required)` | Yes for file rows | Path to the file on your computer (see below) |
| `Creation Date (yyyy-mm-dd hh24:mm:ss.000000)` | No | Format: `2026-01-15 00:00:00.000000` |
| `Renewal Frequency (1 month / 2 month / 3 month / 6 month / 1 year)` | Yes for file rows | Must be one of the listed values exactly |
| `Linked Controls (comma seperated)` | Yes | e.g. `DCF-1` or `DCF-1, DCF-5` |

### Specifying file paths

The `Evidence File Path (required)` column points to the file on your computer. There are two ways to fill this in:

**Option A — Put all your files in a `files/` subfolder next to your CSV (recommended)**

Organize your folder like this:
```
Evidence Upload Script/
    create_evidence.py
    my-evidence.csv
    files/
        InfoSec_Policy.pdf
        Pentest_Report_2026.pdf
        VRA_Salesforce.xlsx
```
Then in the CSV, just write the relative path:
```
files/InfoSec_Policy.pdf
files/Pentest_Report_2026.pdf
```

**Option B — Use the full path to each file**

On Mac, right-click the file, hold Option, and choose "Copy as Pathname". Paste it into the CSV:
```
/Users/yourname/Documents/InfoSec_Policy.pdf
```

### Rows with no evidence (empty shells)

For controls where no evidence exists yet, leave `Owner Email`, `Evidence File Path`, `Creation Date`, and `Renewal Frequency` blank. Only fill in the name and linked controls:

```
No evidence in repository,,,,,,,"DCF-12, DCF-13"
```

These will be created in Drata as placeholder items attached to their controls.

---

## Step 2 — Open Terminal and navigate to this folder

**On a Mac:**
1. Press `Command + Space`, type `Terminal`, press Enter
2. Type `cd ` (with a space), drag this folder from Finder into the Terminal window, press Enter

**On Windows:**
1. Press the Windows key, type `PowerShell`, press Enter
2. Type `cd ` (with a space), drag the folder into the window, press Enter

---

## Step 3 — Run the script

```
python3 create_evidence.py
```

The script will prompt you through four steps:

**Step 1 — CSV file path**
Type the name of your completed CSV and press Enter:
```
my-evidence.csv
```

**Step 2 — API token**
Paste your Drata API token and press Enter. Nothing will appear — this is intentional.

**Step 3 — Workspace ID**
Type your numeric workspace ID and press Enter:
```
4821
```

**Step 4 — Dry run**
Type `y` for a safe test run (nothing is created), or `n` to upload immediately.
Running the dry run first is strongly recommended.

---

## What happens during the run

1. The script connects to Drata and loads all controls and team members
2. Every file path in the CSV is checked — if any file is missing or unsupported, the script stops before uploading anything
3. Each file is read, encoded, and sent to Drata via the API
4. Progress is printed every 25 rows
5. A results file `results_YYYYMMDD_HHMMSS.csv` is saved in this folder when done

End-of-run summary example:
```
--- Execution Summary ---
Total rows attempted: 45
Total succeeded:      44
Total failed:          1
Bucket A (File) - Attempted: 40, Succeeded: 39
Bucket B (No File / Shell) - Attempted: 5, Succeeded: 5
Results written to: results_20260416_143022.csv
```

Open the results file in Excel to see which rows failed and why.

---

## Common issues

| Problem | What to do |
|---------|------------|
| `python3: command not found` | Install Python 3 from python.org, restart Terminal |
| `ModuleNotFoundError: requests` | Run `pip3 install requests` in Terminal, then try again |
| `Error: File not found` | Check the file path in your CSV — make sure the file exists at that exact location |
| `Unsupported file type` | Convert the file to a supported format (PDF is safest) |
| `Unresolved owner email` | That person is not yet in Drata personnel — their rows will be skipped |
| `403 Forbidden` | API token is expired or missing permissions — contact your Drata admin |
| Script appears frozen | It is working — encoding large files takes time. Wait for the next progress line |

---

## Files in this folder

| File | Purpose |
|------|---------|
| `create_evidence.py` | The upload script |
| `evidence-upload-template.csv` | Fill this in with your evidence data |
| `README.md` | This guide |
| `results_*.csv` | Created automatically after each run — your upload log |
