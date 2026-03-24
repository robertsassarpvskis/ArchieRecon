import React, { useState, useRef, useEffect, useCallback } from "react";

const Icon = {
  file: (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
      <polyline points="14 2 14 8 20 8"/>
    </svg>
  ),
  play: (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor">
      <polygon points="5 3 19 12 5 21 5 3"/>
    </svg>
  ),
  save: (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>
      <polyline points="17 21 17 13 7 13 7 21"/>
      <polyline points="7 3 7 8 15 8"/>
    </svg>
  ),
  check: (
    <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="3.5" strokeLinecap="round">
      <polyline points="20 6 9 17 4 12"/>
    </svg>
  ),
  terminal: (
    <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
      <polyline points="4 17 10 11 4 5"/>
      <line x1="12" y1="19" x2="20" y2="19"/>
    </svg>
  ),
  table: (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round">
      <rect x="3" y="3" width="18" height="18" rx="2"/>
      <line x1="3" y1="9" x2="21" y2="9"/>
      <line x1="3" y1="15" x2="21" y2="15"/>
      <line x1="9" y1="3" x2="9" y2="21"/>
    </svg>
  ),
};

function StatusBadge({ entry, category }) {
  if (category === "not_found") return <span className="badge badge-notfound">Not Found</span>;
  if (category === "partial")   return <span className="badge badge-partial">Partial</span>;
  if (category === "overpaid")  return <span className="badge badge-overpaid">Overpaid</span>;
  if (entry.paid_via_api)       return <span className="badge badge-paid">Paid</span>;
  if (entry.api_error)          return <span className="badge badge-error">Error</span>;
  return                               <span className="badge badge-dryrun">Dry Run</span>;
}

function ResultsTable({ results, filter }) {
  if (!results) {
    return (
      <div className="empty-state">
        <div className="empty-icon">{Icon.table}</div>
        <div className="empty-icon-label">No results yet</div>
        <div className="empty-sub">Select a CSV file and run reconciliation</div>
      </div>
    );
  }

  const allRows = [
    ...results.matched.map(r   => ({ ...r, _cat: "matched"   })),
    ...results.partial.map(r   => ({ ...r, _cat: "partial"   })),
    ...results.overpaid.map(r  => ({ ...r, _cat: "overpaid"  })),
    ...results.not_found.map(r => ({ ...r, _cat: "not_found" })),
  ];

  const rows = filter === "all" ? allRows : allRows.filter(r => r._cat === filter);

  if (rows.length === 0) {
    return (
      <div className="empty-state">
        <div className="empty-icon-label">No items in this category</div>
      </div>
    );
  }

  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Reference</th>
            <th>Customer</th>
            <th>Bank Name</th>
            <th>Invoice Amt</th>
            <th>Paid Amt</th>
            <th>Date</th>
            <th>Status</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              <td className="cell-ref">{row.invoice_reference || "—"}</td>
              <td>{row.customer_archie || "—"}</td>
              <td style={{ color: "var(--text2)", fontSize: 12 }}>{row.customer_bank || "—"}</td>
              <td className="cell-amt">
                {row.invoice_amount != null ? `€${Number(row.invoice_amount).toFixed(2)}` : "—"}
              </td>
              <td className="cell-amt" style={{ color: "var(--green)" }}>
                {row.amount != null ? `€${Number(row.amount).toFixed(2)}` : "—"}
              </td>
              <td className="cell-date">{row.date || "—"}</td>
              <td><StatusBadge entry={row} category={row._cat} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function App() {
  const [csvFile,  setCsvFile]  = useState(null);
  const [dryRun,   setDryRun]   = useState(true);
  const [running,  setRunning]  = useState(false);
  const [status,   setStatus]   = useState({ type: "idle", text: "Ready" });
  const [results,  setResults]  = useState(null);
  const [logLines, setLogLines] = useState([]);
  const [filter,   setFilter]   = useState("all");

  const [env] = useState({
    ARCHIE_SPACE_ID:      "startup-house-riga-1",
    ARCHIE_CLIENT_ID:     "ccd94537-212e-4f29-84b8-db9f68f17f5e",
    ARCHIE_CLIENT_SECRET: "Hei3htY.QYkWQq5AKU65gdCEut",
    ARCHIE_API_KEY:       "",
    DAYS_LOOKBACK:        "90",
  });

  const logRef = useRef(null);
  const api    = window.electronAPI;

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [logLines]);

  useEffect(() => {
    if (!api) return;
    const unsub = api.onLog((data) => {
      setLogLines(prev => [...prev, { type: data.type, text: data.text }]);
    });
    return () => { if (typeof unsub === "function") unsub(); };
  }, [api]);

  const handlePickFile = useCallback(async () => {
    if (!api) return alert("Electron API not available.");
    const file = await api.openFile();
    if (file) {
      setCsvFile(file);
      setLogLines(prev => [...prev, { type: "info", text: `File: ${file}` }]);
    }
  }, [api]);

  const handleRun = useCallback(async () => {
    if (!csvFile) return alert("Please select a CSV file first.");
    if (!api)     return alert("Electron API not available.");

    setRunning(true);
    setResults(null);
    setFilter("all");
    setStatus({ type: "running", text: "Running…" });
    setLogLines(prev => [
      ...prev,
      { type: "info", text: `── Started ${new Date().toLocaleTimeString()} · dry-run: ${dryRun} ──` },
    ]);

    try {
      const cleanEnv = Object.fromEntries(
        Object.entries(env).filter(([_, v]) => v.trim() !== "")
      );
      const res = await api.runPython({ csvFile, dryRun, env: cleanEnv });

      if (res.exitCode === 0 || res.results) {
        setResults(res.results);
        setStatus({ type: "success", text: `Done — exit ${res.exitCode}` });
        setLogLines(prev => [...prev, { type: "info", text: "── Complete ──" }]);
      } else {
        setStatus({ type: "error", text: `Exited with code ${res.exitCode}` });
      }
    } catch (err) {
      setStatus({ type: "error", text: err.message });
      setLogLines(prev => [...prev, { type: "stderr", text: err.message }]);
    } finally {
      setRunning(false);
    }
  }, [csvFile, dryRun, env, api]);

  const handleSave = useCallback(async () => {
    if (!results || !api) return;
    const savePath = await api.saveFile("invoice_match_results.json");
    if (!savePath) return;
    const res = await api.writeFile(savePath, JSON.stringify(results, null, 2));
    setLogLines(prev => [...prev, {
      type: res.ok ? "info" : "stderr",
      text: res.ok ? `Saved to: ${savePath}` : `Save failed: ${res.error}`,
    }]);
  }, [results, api]);

  const counts = results ? {
    matched:   results.matched?.length  ?? 0,
    partial:   results.partial?.length  ?? 0,
    overpaid:  results.overpaid?.length ?? 0,
    not_found: results.not_found?.length ?? 0,
  } : null;

  const total = counts ? Object.values(counts).reduce((a, b) => a + b, 0) : 0;

  const tabs = [
    { key: "all",       label: "All" },
    { key: "matched",   label: "Matched" },
    { key: "partial",   label: "Partial" },
    { key: "overpaid",  label: "Overpaid" },
    { key: "not_found", label: "Not Found" },
  ];

  return (
    <div className="app">
      <header className="header">
       
        <span className="header-title">StartUP House Riga</span>
        {!api && (
          <span style={{ fontSize: 11, color: "var(--red)", fontFamily: "var(--mono)" }}>
            ⚠ Browser mode
          </span>
        )}
        <span className="header-sub">Reconciler v1.0</span>
      </header>

      <div className="main">
        <aside className="sidebar">

          <span className="section-label">Bank Statement</span>

          <div
            className={`file-drop-zone ${csvFile ? "active" : ""}`}
            onClick={handlePickFile}
            role="button"
            tabIndex={0}
            onKeyDown={e => e.key === "Enter" && handlePickFile()}
          >
            <div className="file-icon">{Icon.file}</div>
            <span className="file-label">{csvFile ? "Click to change" : "Select CSV file"}</span>
            <span className="file-hint">Bank statement export</span>
          </div>

          {csvFile && <div className="file-path">{csvFile}</div>}

          <span className="section-label" style={{ marginTop: 6 }}>Options</span>

          <div className="checkbox-row" onClick={() => setDryRun(v => !v)}>
            <div className={`checkbox-box ${dryRun ? "checked" : ""}`}>
              {dryRun && Icon.check}
            </div>
            <div className="checkbox-text">
              <div className="checkbox-label">Dry Run</div>
              <div className="checkbox-desc">Preview results without marking invoices as paid</div>
            </div>
          </div>

          <div className={`status-bar status-${status.type}`}>
            <div className="dot" />
            {status.text}
          </div>

          {counts && (
            <div className="summary-grid">
              <div className="summary-pill pill-matched">
                <div className="pill-value">{counts.matched}</div>
                <div className="pill-label">Matched</div>
              </div>
              <div className="summary-pill pill-partial">
                <div className="pill-value">{counts.partial}</div>
                <div className="pill-label">Partial</div>
              </div>
              <div className="summary-pill pill-overpaid">
                <div className="pill-value">{counts.overpaid}</div>
                <div className="pill-label">Overpaid</div>
              </div>
              <div className="summary-pill pill-notfound">
                <div className="pill-value">{counts.not_found}</div>
                <div className="pill-label">Not Found</div>
              </div>
            </div>
          )}

          <div style={{ flex: 1 }} />

          <button
            className="btn btn-primary"
            onClick={handleRun}
            disabled={running || !csvFile}
          >
            {running
              ? <><div className="spinner" /> Running…</>
              : <>{Icon.play} Run Reconciliation</>
            }
          </button>

        </aside>

        <div className="right-panel">
          <div className="results-area">
            <div className="results-toolbar">
              <span className="results-title">
                Results{counts && <span style={{ color: "var(--muted)", fontWeight: 400 }}> — {total} total</span>}
              </span>
              <div className="filter-tabs">
                {tabs.map(t => (
                  <button
                    key={t.key}
                    className={`filter-tab ${filter === t.key ? "active" : ""}`}
                    onClick={() => setFilter(t.key)}
                    disabled={!results}
                  >
                    {t.label}
                    {counts && t.key !== "all" && counts[t.key] > 0 && (
                      <span style={{ marginLeft: 4, opacity: 0.6 }}>{counts[t.key]}</span>
                    )}
                  </button>
                ))}
              </div>
              <button className="save-btn-inline" onClick={handleSave} disabled={!results}>
                {Icon.save} Export JSON
              </button>
            </div>

            <ResultsTable results={results} filter={filter} />
          </div>

          <div className="log-area">
            <div className="log-header">
              <span className="log-title">{Icon.terminal} Console</span>
              <button className="log-clear" onClick={() => setLogLines([])}>Clear</button>
            </div>
            <div className="log-scroll" ref={logRef}>
              {logLines.length === 0
                ? <div className="log-line" style={{ color: "var(--muted)" }}>Waiting for output…</div>
                : logLines.map((l, i) => (
                    <div key={i} className={`log-line ${l.type}`}>{l.text}</div>
                  ))
              }
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}