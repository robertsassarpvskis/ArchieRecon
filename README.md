# Archie Reconciler — Desktop App

A cross-platform Electron + React desktop application for the Archie invoice reconciliation script.

---

## Project Structure

```
archie-reconciler/
├── package.json          ← Root: Electron scripts & electron-builder config
├── electron/
│   ├── main.js           ← Electron main process (window, IPC, Python spawner)
│   └── preload.js        ← Secure bridge (contextBridge) to renderer
├── frontend/
│   ├── package.json      ← React (CRA) dependencies
│   ├── public/
│   │   └── index.html
│   └── src/
│       ├── index.js
│       ├── App.jsx       ← Full UI: file picker, dry-run, results table, log
│       └── styles.css
├── backend/
│   └── reconcile.py      ← Your Python script (unchanged logic)
└── README.md
```

---

## Prerequisites

| Tool | Version |
|------|---------|
| Node.js | ≥ 18 |
| npm | ≥ 9 |
| Python | ≥ 3.9 (must be on PATH as `python3` / `python`) |
| pip packages | `requests pandas` |

Install Python dependencies:
```bash
pip install requests pandas
```

---

## Development Setup

### 1. Install dependencies

```bash
# Root (Electron + dev tools)
npm install

# Frontend (React)
cd frontend && npm install && cd ..
```

### 2. Run in development mode

```bash
npm run dev
```

This command:
- Starts the React dev server on `http://localhost:3000` (via `react-scripts start`)
- Waits for it to be ready, then opens Electron pointing at that URL
- Electron DevTools open automatically in dev mode

> **Tip:** Changes to React files hot-reload instantly. Changes to `electron/main.js` require restarting the command.

---

## Environment Variables

Fill in the **Environment** panel in the sidebar at runtime, or set them in your shell before launching:

| Variable | Required | Description |
|----------|----------|-------------|
| `ARCHIE_SPACE_ID` | ✅ | Your Archie workspace ID |
| `ARCHIE_CLIENT_ID` | ✅ (or API key) | OAuth2 client ID |
| `ARCHIE_CLIENT_SECRET` | ✅ (or API key) | OAuth2 client secret |
| `ARCHIE_API_KEY` | ✅ (or OAuth) | Static bearer token fallback |
| `DAYS_LOOKBACK` | No (default `90`) | Days of invoices to fetch |

---

## How It Works

1. **File Selection** — Native OS file picker filtered to `.csv` files.
2. **Dry Run checkbox** — When checked, passes `--dry-run` to Python; no invoices are marked paid.
3. **Run Reconciliation** — Electron spawns `python3 backend/reconcile.py [--dry-run]` with:
   - `CSV_FILE` env var set to the selected path
   - All env vars from the UI panel passed through
4. **Streaming log** — `stdout` + `stderr` from Python stream in real-time to the Console panel.
5. **Results** — After the script exits, `invoice_match_results.json` (written next to the CSV) is read and displayed in a filterable table.
6. **Export** — "Export JSON" opens a native Save dialog to copy the results file anywhere.

---

## Building Standalone Apps

### Build React first, then package:

```bash
# Build for current platform
npm run build

# Build specifically for Windows (.exe installer)
npm run build:win

# Build specifically for macOS (.dmg)
npm run build:mac
```

Output is placed in the `dist/` folder.

### Windows cross-compile from macOS/Linux

```bash
npm install --save-dev wine   # macOS via Homebrew: brew install --cask wine-stable
npm run build:win
```

### macOS notarization (optional, for distribution)

Add to `package.json` → `build.mac`:
```json
"notarize": true,
"hardenedRuntime": true,
"entitlements": "assets/entitlements.mac.plist"
```

And set:
```bash
export APPLE_ID="you@example.com"
export APPLE_ID_PASSWORD="app-specific-password"
export APPLE_TEAM_ID="XXXXXXXXXX"
```

---

## Bundling Python with the App (Optional)

For true standalone distribution (users without Python installed):

1. Use **PyInstaller** to bundle `reconcile.py` into a single binary:
   ```bash
   cd backend
   pyinstaller --onefile reconcile.py --name reconcile
   ```
2. Add the binary to `electron-builder` `extraResources`:
   ```json
   {
     "from": "backend/dist/reconcile",
     "to": "backend/reconcile"
   }
   ```
3. Update `getPythonPath()` in `electron/main.js` to call the binary directly instead of `python3 script.py`.

---

## Scripts Reference

| Command | Description |
|---------|-------------|
| `npm run dev` | Start dev mode (React + Electron) |
| `npm run react` | Start React dev server only |
| `npm run build` | Build for current platform |
| `npm run build:win` | Build Windows NSIS installer |
| `npm run build:mac` | Build macOS DMG |

---

## Troubleshooting

**"python3 not found"** — Ensure Python 3 is on your `PATH`. On Windows, `python` (not `python3`) is typical; `main.js` uses `python` on Windows automatically.

**Script runs but no results appear** — Check the Console panel for Python errors. Most common cause: missing env vars (`ARCHIE_SPACE_ID`, credentials).

**CSV not parsed correctly** — The parser reads columns by position (2=date, 3=customer, 4=description, 5=amount). Adjust `BankParser.parse_payments()` in `backend/reconcile.py` if your CSV layout differs.

**White screen in packaged app** — Ensure `"homepage": "./"` is set in `frontend/package.json` (already done) and that `frontend/build` exists before packaging (`npm run build`).
