import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, useApi } from "../api";
import ImportPreview from "../components/ImportPreview";
import { Card, useToast } from "../components/ui";
import { dateLabel } from "../format";

const STATUS = { ok: "good", duplicate_file: "", failed: "critical", needs_password: "warning", processing: "info", undone: "" };
const STATUS_LABEL = { ok: "imported", duplicate_file: "already imported", failed: "failed", needs_password: "needs password", processing: "processing", undone: "undone" };

function RetryRow({ name, onDone }) {
  const [pw, setPw] = useState("");
  const toast = useToast();
  const retry = async () => {
    const r = await api.post("/api/imports/retry", { filename: name, password: pw || null });
    toast(r.status === "ok" ? `Imported ${r.added} transactions` : r.error || r.status);
    onDone();
  };
  return (
    <div className="row" style={{ padding: "6px 0", justifyContent: "space-between" }}>
      <span>{name}</span>
      <span className="row">
        <input type="password" placeholder="PDF password (one time)" value={pw} onChange={(e) => setPw(e.target.value)} />
        <button onClick={retry}>Retry</button>
      </span>
    </div>
  );
}

export default function Imports({ onImported }) {
  const { data, reload } = useApi("/api/imports");
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [last, setLast] = useState(null);
  const previews = useApi("/api/imports/preview");
  const accounts = useApi("/api/accounts");
  const pending = previews.data?.items || [];
  const input = useRef();
  const toast = useToast();

  const upload = async (files) => {
    if (!files.length) return;
    setBusy(true);
    const fd = new FormData();
    for (const f of files) fd.append("files", f);
    try {
      await api.post("/api/imports/preview", fd);
      setLast(null);
    } catch (e) { toast(e.message); }
    setBusy(false);
    previews.reload();
  };
  // One import can change what the other previews show (duplicates, accounts), so refresh everything.
  const refresh = () => { previews.reload(); accounts.reload(); reload(); onImported?.(); };
  const imported = (r) => { setLast((l) => [...(l || []), r]); refresh(); };
  const undo = async (id) => {
    try {
      const s = await api.get(`/api/imports/${id}/undo`);
      const lines = s.investment
        ? [`Undo "${s.filename}"? Your holdings go back to how they were before it.`]
        : [`Undo "${s.filename}"? This removes ${s.removed} transaction${s.removed === 1 ? "" : "s"}.`];
      if (s.edited) lines.push(`${s.edited} of them have your own changes (category, note, split or hidden), which will be lost.`);
      if (s.restored) lines.push(s.restored === 1 ? "1 entry you logged by hand comes back." : `${s.restored} entries you logged by hand come back.`);
      if (s.kept) lines.push(s.kept === 1 ? "1 stays, because another imported statement has it too."
        : `${s.kept} stay, because another imported statement has them too.`);
      lines.push("A backup is saved first.");
      if (!confirm(lines.join("\n\n"))) return;
      setBusy(true);
      await api.post(`/api/imports/${id}/undo`);
      setLast((l) => { const rest = (l || []).filter((r) => r.import_id !== id); return rest.length ? rest : null; });
      toast(`Undone: ${s.filename}`);
      refresh();
    } catch (e) { toast(e.message); }
    setBusy(false);
  };
  const scan = async () => {
    setBusy(true);
    const r = await api.post("/api/imports/scan");
    setLast(r.results);
    if (!r.results.length) toast("Inbox is empty");
    setBusy(false);
    reload();
    onImported?.();
  };
  if (!data) return null;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Import statements</h1>
          <div className="sub">Bank and card statements (PDF, CSV, XLS/XLSX), CAMS/KFintech and NSDL/CDSL CAS, broker tradebooks.</div>
        </div>
        <button onClick={scan} disabled={busy}>Scan inbox now</button>
      </div>

      <div className={`dropzone ${over ? "over" : ""}`}
           onDragOver={(e) => { e.preventDefault(); setOver(true); }}
           onDragLeave={() => setOver(false)}
           onDrop={(e) => { e.preventDefault(); setOver(false); upload([...e.dataTransfer.files]); }}
           onClick={() => input.current.click()}>
        <input ref={input} type="file" multiple hidden
               onChange={(e) => { const files = [...e.target.files]; e.target.value = ""; upload(files); }} />
        <h2 style={{ marginBottom: 4 }}>{busy ? "Working…" : "Drop this month's statements here"}</h2>
        <div>or click to choose files. You check everything before it's saved, and duplicates are skipped.</div>
      </div>
      <div className="sub" style={{ margin: "10px 0 20px" }}>
        Fully hands-off: save statements into <code>{data.inbox_path}</code> and they're imported without a preview
        while the app is running (or the next time it starts). You can undo any import below. Locked PDFs are opened with the passwords you save in <Link to="/settings">Settings</Link>.
      </div>

      {previews.error && <div className="up-bad">Couldn't load previews: {previews.error.message}</div>}
      {pending.map((p) => (
        <ImportPreview key={p.token} p={p} accounts={(accounts.data || []).filter((a) => a.type !== "cash")}
                       onChanged={previews.reload} onImported={imported} />
      ))}

      {last && (
        <Card title="Just imported" className="appear">
          {last.map((r, i) => (
            <div className="row" key={i} style={{ justifyContent: "space-between", padding: "4px 0" }}>
              <span>{r.file} {r.account && <span className="muted">→ {r.account}</span>}</span>
              <span className="row">
                {r.status === "ok" && <span className="muted">{r.added} new{r.duplicates ? `, ${r.duplicates} duplicates skipped` : ""}{r.merged ? `, ${r.merged} matched your logged entries` : ""}{r.parser === "claude" ? " · read by Claude" : ""}</span>}
                {r.error && <span className="up-bad" style={{ fontSize: 12 }}>{r.error}</span>}
                <span className={`status ${STATUS[r.status]}`}>{STATUS_LABEL[r.status]}</span>
                {r.import_id && <button className="ghost" disabled={busy} onClick={() => undo(r.import_id)}>Undo</button>}
              </span>
            </div>
          ))}
        </Card>
      )}

      {!!data.failed.length && (
        <div style={{ marginTop: 16 }}>
          <Card title="Needs attention">
            {data.failed.map((f) => <RetryRow key={f} name={f} onDone={() => { reload(); onImported?.(); }} />)}
          </Card>
        </div>
      )}

      <div style={{ marginTop: 16 }}>
        <Card title="History" flush>
          <div className="table-wrap">
            <table>
              <thead><tr><th>When</th><th>File</th><th>Account</th><th>Period</th><th className="num">New</th><th className="num">Dupes</th><th className="pin-right">Status</th></tr></thead>
              <tbody>
                {data.history.map((h) => (
                  <tr key={h.id}>
                    <td className="muted" style={{ whiteSpace: "nowrap" }}>{h.imported_at.slice(0, 16)}</td>
                    <td>{h.filename}{h.error && <div className="up-bad" style={{ fontSize: 12 }}>{h.error}</div>}</td>
                    <td>{h.account || "—"}</td>
                    <td className="muted" style={{ whiteSpace: "nowrap" }}>{h.period_start ? `${dateLabel(h.period_start)} – ${dateLabel(h.period_end)}` : "—"}</td>
                    <td className="num">{h.n_added}</td>
                    <td className="num">{h.n_duplicates}</td>
                    <td className="pin-right"><span title={h.parser ? `Read by: ${h.parser}` : undefined} className={`status ${STATUS[h.status]}`}>{STATUS_LABEL[h.status] || h.status}</span> {h.can_undo ? <button className="ghost" disabled={busy} onClick={() => undo(h.id)}>Undo</button> : null}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      </div>
    </>
  );
}
