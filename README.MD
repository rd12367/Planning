# Watford Planning Application Reporter

A Python CLI tool that takes a Watford planning reference number, searches the Public Access portal, downloads available documents, and generates a structured report that groups and summarizes material such as:

- Site plans
- Proposed plans
- Existing plans
- Design/access statements
- Other supporting documents

## Quick start

1. Create and activate a virtual environment.
2. Install dependencies:

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

3. Run:

```bash
python watford_planning_report.py --reference 24_1234 --output-dir reports
```

The tool will create:

- `reports/<reference>/downloads/` with downloaded files
- `reports/<reference>/report.md` with a full structured report

## Notes

- The portal structure can change. The scraper uses resilient selectors and will fail with a helpful error if required fields/tabs move.
- Summaries are extractive (text pulled from source docs) and intended as a first-pass assistant, not a legal/planning determination.
- Please ensure your usage complies with the website's terms.
