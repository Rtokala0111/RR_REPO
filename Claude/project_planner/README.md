# Project Planner

A local web app for SAP and IT delivery work. It builds project plans, ROM estimates, cutover plans, QADRI logs, SAP note registers, UT/SIT/UAT scripts and timesheets.

## Run

```powershell
cd project_planner
python app.py        # then open http://127.0.0.1:5050
```

## Tabs

| Tab | What it does |
|---|---|
| Setup | Project details, Delivery Manager, team, scope (modules, RICEFW), test-script ownership, SOW phases and milestones, PCRs. AI can read a SOW or PCR and fill these in. |
| Project Plan | Ownership-based task plan. Mark status and actual hours here, or in the Excel and upload it back. |
| ROM Builder | House-format ROM exported as **Excel** (Scope / Project Plan / ROM / Assumptions), **PowerPoint** (on your corporate master) and **Word**. Start from a template, from this project's plan, or from an AI-written draft based on a brief and documents. FTE per week × 40 h, plus contingency and management buffer. Optional additional scope is shown but left out of the total. |
| Effort (RICEFW) | Bottom-up estimate from module size, RICEFW complexity and overheads. |
| QADRI & SAP Notes | QADRI log. AI review suggests SAP notes, which stay unverified until you check them. Paste a note's text from SAP for Me to record its resolution. |
| UT / SIT / UAT | Script library, or AI-written scripts. |
| Cutover, Timesheets, AI Assistant, Settings | Cutover runbook; timesheets per person from Completed tasks; architect Q&A; API key and model. |

## ROM templates

These are in `rom_templates.py`, written from the reference ROMs:

- SPS / add-on upgrade (SUM)
- Kernel upgrade
- OS/DB migration
- DB upgrade
- Refresh / restore
- BTP Cloud Foundry + Cloud Connector

To add a new template, copy an existing entry.

## PowerPoint master

ROM decks use the layouts in `templates/rom_master.pptx`. To use a different master, upload a .pptx in ROM Builder → Upload master.

## AI

AI features use Claude (`claude-opus-5-5`). To enable them, run `ant auth login`, set `ANTHROPIC_API_KEY`, or save a key in Settings. The key is stored in `data/config.json`, which is git-ignored. Everything else works without AI.
