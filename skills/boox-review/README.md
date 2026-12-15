# Boox Review

Two-way pen-review workflow for Onyx Boox e-ink tablets (inspired by [William Koch's Inkwell](https://www.william-koch.com/projects/remarkable/)). Coding agents render Markdown plans, specs, or reports into 3:4 e-ink PDFs with a dedicated margin-notes column and dotted sketch page, sync them to the tablet via Syncthing for native zero-latency Wacom pen annotation in **NeoReader**, and pull back annotated pages as PNGs for vision review.

## Architecture

```
Coding Agent (boox-review CLI, stdlib-only Python)
        │  HTTPS/HTTP + Bearer token
        ▼
boox-bridge (FastAPI + WeasyPrint + PyMuPDF, Docker)
        │  /storage/boox/{inbox,notes,archive}
        ▼
Syncthing (server) ◄──► Syncthing-Fork (Onyx Boox)
                              │
                              ▼
                  /sdcard/Download/Inbox/ (NeoReader PDF markup)
                  /sdcard/note/           (Boox Notes exports)
```

## Server Setup (`boox-bridge` + Syncthing)

1. Run **Syncthing** on your server and **Syncthing-Fork** on your Boox, sharing two bidirectional folders:
   - `boox-inbox`: server `./data/inbox` ↔ Boox `/sdcard/Download/Inbox`
   - `boox-notes`: server `./data/notes` ↔ Boox `/sdcard/note`
   - Optional: set `fsWatcherDelayS` to `2` on both folders for near-instant sync.
2. Deploy `server/` on the same server (bind to LAN or Tailnet — do not expose publicly):
   ```bash
   cd server
   mkdir -p data/inbox data/notes data/archive
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > boox-bridge.token
   chmod 600 boox-bridge.token
   docker compose up -d --build
   ```

## Client Setup (`boox-review` CLI)

`scripts/boox-review` has **zero third-party dependencies** (Python 3 stdlib only).

```bash
install -m 755 scripts/boox-review ~/.local/bin/boox-review
mkdir -p ~/.config/boox-review
cat > ~/.config/boox-review/config.json <<'EOF'
{
  "url": "http://<bridge-host>:8098",
  "token": "<paste-boox-bridge.token>"
}
EOF
chmod 600 ~/.config/boox-review/config.json

boox-review list
```

You can also configure via environment variables `BOOX_BRIDGE_URL`, `BOOX_BRIDGE_TOKEN`, and `BOOX_REVIEW_CONFIG`.

## Usage

```bash
# Send Markdown (renders 3:4 e-ink PDF with margin notes, checkboxes, and sketch page)
boox-review send plan.md --title "Migration Plan" --source "my-repo"

# Send from stdin or an existing PDF
cat spec.md | boox-review send - --title "API Spec"
boox-review send design.pdf

# Check status and pull rendered PNGs of changed pages
boox-review list
boox-review status migration-plan
boox-review pull migration-plan --pages changed --out /tmp/boox-review/migration

# Read exported handwritten Boox Notes
boox-review pull "MyNote/MyNote.pdf" --folder notes

# Archive off the Boox Inbox once finished
boox-review archive migration-plan
```
