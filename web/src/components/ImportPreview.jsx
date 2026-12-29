import { useState } from "react";
import { api } from "../api";
import { dateLabel, inr, titleCase } from "../format";
import { Amount, Card, useToast } from "./ui";

const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const Figure = ({ label, children }) => <div><div className="label">{label}</div><div className="value">{children}</div></div>;

function BalanceCheck({ check }) {
  if (!check) return <span className="status">No running balance in this file, so amounts can't be checked</span>;
  if (!check.mismatches) return <span className="status good">Balance check passed: every amount adds up</span>;
  return (
    <span className="status warning">
      {plural(check.mismatches, "row")} {check.mismatches === 1 ? "doesn't" : "don't"} add up. Compare the highlighted
      amounts with your statement; a row may also be missing.
    </span>
  );
}

function Password({ p, act, busy }) {
  const [pw, setPw] = useState("");
  const open = () => pw && act(() => api.patch(`/api/imports/preview/${p.token}`, { password: pw }));
  return (
    <div className="row">
      <span className="sub">{p.error}</span>
      <input type="password" placeholder="PDF password" value={pw} onChange={(e) => setPw(e.target.value)}
             onKeyDown={(e) => e.key === "Enter" && open()} />
      <button className="primary" disabled={!pw || busy} onClick={open}>{busy ? "Opening…" : "Open"}</button>
    </div>
  );
}

/** One uploaded file, checked by the user before anything is saved. */
export default function ImportPreview({ p, accounts, onChanged, onImported }) {
  const [skip, setSkip] = useState(() => new Set());
  const [showDupes, setShowDupes] = useState(false);
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  const act = async (fn, done = onChanged) => {
    setBusy(true);
    try { done(await fn()); } catch (e) { toast(e.message); onChanged(); }
    setBusy(false);
  };
  const discard = () => act(() => api.del(`/api/imports/preview/${p.token}`));
  const save = () => act(() => api.post(`/api/imports/preview/${p.token}/confirm`, { skip: [...skip] }), onImported);
  const discardButton = <button className="ghost" disabled={busy} onClick={discard}>Discard</button>;

  if (p.status !== "ready" || p.kind === "investment") {
    return (
      <Card title={p.file} extra={discardButton} className="preview appear">
        {p.status === "needs_password" ? <Password p={p} act={act} busy={busy} />
          : p.status !== "ready" ? <span className={`status ${p.status === "failed" ? "critical" : ""}`}>{p.error}</span>
          : (
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span>
                Investment statement{p.as_of ? ` as of ${dateLabel(p.as_of)}` : ""}: {plural(p.added, "entry").replace("entrys", "entries")} to add or update.
                {p.warning && <div className="up-bad" style={{ fontSize: 12 }}>{p.warning}</div>}
              </span>
              <button className="primary" disabled={busy} onClick={save}>{busy ? "Importing…" : "Import"}</button>
            </div>
          )}
      </Card>
    );
  }

  const fresh = p.rows.filter((r) => r.status !== "duplicate");
  const dupes = p.rows.length - fresh.length;
  const chosen = fresh.filter((r) => !skip.has(r.i));
  const total = (sign) => chosen.reduce((s, r) => s + (Math.sign(r.amount) === sign ? Math.abs(r.amount) : 0), 0);
  const visible = showDupes ? p.rows : fresh;
  const toggle = (i) => setSkip((old) => { const n = new Set(old); if (!n.delete(i)) n.add(i); return n; });
  const toggleAll = () => setSkip(chosen.length === fresh.length ? new Set(fresh.map((r) => r.i)) : new Set());
  const listed = accounts.some((a) => a.id === p.account.id);

  return (
    <Card title={p.file} extra={<span className="pill">Not saved yet</span>} className="preview appear">
      <div className="row">
        <label className="row">Account
          <select value={p.account.id} disabled={busy}
                  onChange={(e) => act(() => api.patch(`/api/imports/preview/${p.token}`, { account_id: +e.target.value }))}>
            {!listed && <option value={p.account.id}>{p.account.name}</option>}
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        </label>
        {p.account_is_new && <span className="pill user">new account</span>}
        <span className="sub">{dateLabel(p.period_start)} – {dateLabel(p.period_end)}</span>
      </div>
      <div className="preview-stats">
        <Figure label="To import">{chosen.length}</Figure>
        <Figure label="Already in the app">{dupes}</Figure>
        <Figure label="Money in">{inr(total(1))}</Figure>
        <Figure label="Money out">{inr(total(-1))}</Figure>
        {p.closing_balance !== null && <Figure label="Closing balance">{inr(p.closing_balance)}</Figure>}
        {p.total_due !== null && <Figure label="Total due">{inr(p.total_due)}</Figure>}
      </div>
      <div className="row" style={{ marginBottom: 10, justifyContent: "space-between" }}>
        <BalanceCheck check={p.balance_check} />
        {dupes > 0 && (
          <label className="row sub">
            <input type="checkbox" checked={showDupes} onChange={(e) => setShowDupes(e.target.checked)} /> Show duplicates
          </label>
        )}
      </div>
      {visible.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th><input type="checkbox" aria-label="Select all rows" disabled={!fresh.length || busy}
                           checked={fresh.length > 0 && chosen.length === fresh.length} onChange={toggleAll} /></th>
                <th>Date</th><th>Description</th><th>Category</th><th className="num">Amount</th><th className="num">Balance</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((r) => {
                const dupe = r.status === "duplicate";
                return (
                  <tr key={r.i} className={`${dupe || skip.has(r.i) ? "off" : ""} ${r.balance_ok ? "" : "bad"}`}>
                    <td><input type="checkbox" aria-label={`Import ${r.description}`} disabled={dupe || busy}
                               checked={!dupe && !skip.has(r.i)} onChange={() => toggle(r.i)} /></td>
                    <td style={{ whiteSpace: "nowrap" }}>{dateLabel(r.date)}</td>
                    <td className="desc">
                      <div className="cp">
                        {titleCase(r.counterparty) || "—"}
                        {dupe && <span className="pill" style={{ marginLeft: 6 }}>already in the app</span>}
                        {r.status === "merged" && <span className="pill user" style={{ marginLeft: 6 }}>matches your logged entry</span>}
                      </div>
                      <div className="raw" title={r.description}>{r.description}</div>
                    </td>
                    <td className="muted">{r.category}</td>
                    <td className="num"><Amount value={r.amount} /></td>
                    <td className="num muted">{r.balance === null ? "—" : inr(r.balance, true)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <div className="row" style={{ marginTop: 14, justifyContent: "flex-end" }}>
        {discardButton}
        <button className="primary" disabled={busy || (!chosen.length && skip.size > 0)} onClick={save}>
          {busy ? "Working…" : chosen.length ? `Import ${plural(chosen.length, "transaction")}` : "Save balance only"}
        </button>
      </div>
    </Card>
  );
}
