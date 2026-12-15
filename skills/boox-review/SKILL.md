---
name: boox-review
description: Send plans, specs, reports, or PDFs to an Onyx Boox e-ink tablet for native stylus annotation in NeoReader, and pull back annotated pages or exported handwritten Boox Notes as PNGs to read with vision. Use when asked to send a document to a Boox for pen review or to read handwritten feedback and sketches from a Boox.
---

# Boox Review (`boox-review`)

Two-way pen-review workflow between coding agents and an Onyx Boox e-ink tablet backed by Syncthing and `boox-bridge`.

## How it works

1. **Send**: `boox-review send <file.md|file.pdf>` renders Markdown into a 3:4 e-ink PDF (`157mm × 210mm`) with a right-hand margin-notes column, pen-tickable checkboxes (`☐`), a Review Decision box, and a dotted sketch page at the end (or uploads an existing PDF). Syncthing pushes it to `/sdcard/Download/Inbox/<slug>.pdf` on the tablet.
2. **Annotate**: The user opens the PDF in Boox **NeoReader**, writes margin notes, circles/crosses out text, ticks checkboxes, or draws sketches with the stylus, and closes the document. NeoReader embeds the ink into the PDF and Syncthing syncs it back.
3. **Pull & read**: `boox-review pull <slug>` compares the synced PDF against the clean original baseline, identifies modified/annotated pages, and renders them to PNGs with all ink annotations included. Inspect every changed PNG with your vision/file-reading tool.
4. **Archive**: Run `boox-review archive <slug>` once the feedback has been applied to move the PDF out of the tablet Inbox into the server archive.

## Commands

Resolve the CLI as `boox-review` (if on `PATH`) or `<skill-dir>/scripts/boox-review`.

```bash
# Send a Markdown plan/spec/report (or pipe from stdin with '-')
boox-review send plan.md --title "Auth Refactor Plan" --source "my-repo" --author claude

# Send an existing PDF directly
boox-review send report.pdf --title "Architecture Report"

# List inbox reviews ([ANNOTATED] vs [pending]) and exported Boox Notes
boox-review list

# Check annotation status and changed page numbers for one document
boox-review status auth-refactor-plan

# Pull rendered PNGs of changed pages (or all pages) for vision inspection
boox-review pull auth-refactor-plan --pages changed --out /tmp/boox-review/auth
boox-review pull auth-refactor-plan --pages all

# Pull a handwritten notebook exported from Boox Notes
boox-review pull "Notebook/Notebook.pdf" --folder notes

# Clean up the tablet Inbox after applying feedback
boox-review archive auth-refactor-plan
```

## Writing good pen-review documents

- Keep sections scannable with numbered options, short paragraphs, and Markdown task boxes (`- [ ] Option A`) — they render as pen-tickable checkboxes (`☐`).
- Put open design questions directly in the document so the reviewer can circle an answer or write a short margin note without touching a keyboard.
- Keep the default Review Decision box and dotted sketch page for plans/proposals; pass `--no-decision-box` and `--no-notes-page` for plain reading material.
- After `boox-review pull`, inspect every `[CHANGED]` PNG visually before replying or editing code — handwritten margin notes, arrows, strikethroughs, and ticked boxes are visual, not extracted text.

## Configuration

The CLI reads `BOOX_BRIDGE_URL` and `BOOX_BRIDGE_TOKEN` from the environment, or from `~/.config/boox-review/config.json` (`chmod 600`):

```json
{
  "url": "http://<bridge-host>:8098",
  "token": "<bearer-token>"
}
```

See `README.md` in this skill directory for deploying `server/` (`boox-bridge`) with Syncthing.
