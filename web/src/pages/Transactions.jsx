import { Fragment, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, qs, useApi } from "../api";
import { Amount, Card, CategorySelect, KindPill, useToast } from "../components/ui";
import { dateLabel, inr, KIND_LABEL, monthLabel, titleCase } from "../format";

function SplitEditor({ txn, people, onDone }) {
  const [rows, setRows] = useState([]);
  useEffect(() => {
    api.get(`/api/transactions/${txn.id}/splits`).then((r) =>
      setRows(r.length ? r.map((s) => ({ person_id: s.person_id, share: s.share })) : [{ person_id: "", share: "" }]));
  }, [txn.id]);
  const save = async () => {
    await api.put(`/api/transactions/${txn.id}/splits`,
      rows.filter((r) => r.person_id && r.share).map((r) => ({ person_id: +r.person_id, share: +r.share })));
    onDone();
  };
  const each = Math.abs(txn.amount) / (rows.length + 1);
  return (
    <div className="row" style={{ padding: "8px 0", alignItems: "flex-end" }}>
      <span className="muted">Split {inr(Math.abs(txn.amount))}. Others owe you:</span>
      {rows.map((r, i) => (
        <span className="row" key={i}>
          <select value={r.person_id} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, person_id: e.target.value } : x)))}>
            <option value="">Person…</option>
            {people.map((p) => <option key={p.id} value={p.id}>{titleCase(p.name)}</option>)}
          </select>
          <input type="number" style={{ width: 100 }} value={r.share} placeholder={Math.round(each)}
                 onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, share: e.target.value } : x)))} />
        </span>
      ))}
      <button className="ghost" onClick={() => setRows([...rows, { person_id: "", share: "" }])}>+ person</button>
      <button className="ghost" onClick={() => setRows(rows.map((r) => ({ ...r, share: Math.round(each) })))}>Equal</button>
      <button className="primary" onClick={save}>Save split</button>
    </div>
  );
}

const LAST_ACCOUNT_KEY = "fm:lastManualAccount";

function AddTransaction({ accounts, cats, people, onAdded, onClose }) {
  const today = new Date().toISOString().slice(0, 10);
  const remembered = (() => { try { return localStorage.getItem(LAST_ACCOUNT_KEY); } catch { return null; } })();
  const cash = accounts.find((a) => a.type === "cash");
  const [f, setF] = useState({
    date: today, direction: "out", amount: "", description: "", category: "", notes: "", person_id: "",
    account_id: remembered && accounts.some((a) => String(a.id) === remembered) ? remembered : String(cash?.id ?? accounts[0]?.id ?? ""),
  });
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const set = (k) => (e) => setF({ ...f, [k]: e.target ? e.target.value : e });
  const acct = accounts.find((a) => String(a.id) === f.account_id);
  const submit = async (keepOpen) => {
    setBusy(true);
    try {
      const r = await api.post("/api/transactions", {
        ...f, account_id: +f.account_id, amount: +f.amount, category: f.category || null,
        notes: f.notes || null, person_id: f.person_id ? +f.person_id : null,
      });
      try { localStorage.setItem(LAST_ACCOUNT_KEY, f.account_id); } catch { /* private mode */ }
      toast(`Added ${inr(+f.amount)} · ${r.category}`);
      onAdded();
      if (keepOpen) setF({ ...f, amount: "", description: "", notes: "", person_id: "" });
      else onClose();
    } catch (e) { toast(e.message); }
    setBusy(false);
  };
  const ok = f.date && +f.amount > 0 && f.description.trim() && f.account_id;
  return (
    <Card title="Add a transaction" extra={<button className="ghost" onClick={onClose}>Close</button>}>
      <div className="form" onKeyDown={(e) => e.key === "Enter" && ok && !busy && submit(false)}>
        <label>Type
          <select value={f.direction} onChange={set("direction")}>
            <option value="out">Money out (spent / paid)</option>
            <option value="in">Money in (received)</option>
          </select>
        </label>
        <label>Amount ₹<input type="number" step="0.01" min="0" autoFocus value={f.amount} onChange={set("amount")} /></label>
        <label>Paid to / what for
          <input value={f.description} onChange={set("description")} placeholder="Chai at office, Prem: vegetables…" />
        </label>
        <label>Date<input type="date" value={f.date} max={today} onChange={set("date")} /></label>
        <label>Account
          <select value={f.account_id} onChange={set("account_id")}>
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        </label>
        <label>Category
          <CategorySelect className="" categories={cats} value={f.category} onChange={set("category")} allowEmpty="Auto-detect" />
        </label>
        <label>Person (optional)
          <select value={f.person_id} onChange={set("person_id")}>
            <option value="">—</option>
            {people.map((p) => <option key={p.id} value={p.id}>{titleCase(p.name)}</option>)}
          </select>
        </label>
        <label>Note (optional)<input value={f.notes} onChange={set("notes")} /></label>
      </div>
      <div className="row" style={{ marginTop: 12, justifyContent: "space-between" }}>
        <span className="sub">
          {acct && acct.type !== "cash"
            ? `When the ${acct.name} statement arrives, this merges with the bank's entry (same amount, within 3 days), keeping your category and note.`
            : "Cash spends never appear on a statement, so log them here."}
        </span>
        <span className="row">
          <button disabled={!ok || busy} onClick={() => submit(true)}>Save & add another</button>
          <button className="primary" disabled={!ok || busy} onClick={() => submit(false)}>Save</button>
        </span>
      </div>
    </Card>
  );
}

export default function Transactions() {
  const [params, setParams] = useSearchParams();
  const f = Object.fromEntries(params.entries());
  const [remember, setRemember] = useState(true);
  const [splitFor, setSplitFor] = useState(null);
  const [adding, setAdding] = useState(false);
  const [search, setSearch] = useState(f.search || "");
  const toast = useToast();
  const { data, reload } = useApi(`/api/transactions${qs({ ...f, limit: 1000 })}`);
  const cats = useApi("/api/categories").data || [];
  const accounts = useApi("/api/accounts").data || [];
  const months = useApi("/api/overview").data?.months || [];
  const people = useApi("/api/people").data || [];

  const set = (k, v) => {
    const n = new URLSearchParams(params);
    if (v) n.set(k, v); else n.delete(k);
    setParams(n);
  };
  useEffect(() => {
    const id = setTimeout(() => { if ((f.search || "") !== search) set("search", search); }, 350);
    return () => clearTimeout(id);
  }, [search]); // eslint-disable-line react-hooks/exhaustive-deps

  const patch = async (t, body) => {
    const r = await api.patch(`/api/transactions/${t.id}`, body);
    if (r.also_updated) toast(`Also re-categorized ${r.also_updated} other transaction(s) from ${titleCase(t.counterparty)}`);
    reload();
  };

  const items = data?.items || [];
  const totalIn = items.filter((t) => t.amount > 0 && !t.excluded).reduce((s, t) => s + t.amount, 0);
  const totalOut = items.filter((t) => t.amount < 0 && !t.excluded).reduce((s, t) => s + t.amount, 0);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Transactions</h1>
          <div className="sub">{data?.total ?? 0} shown · in {inr(totalIn)} · out {inr(-totalOut)}</div>
        </div>
        <div className="row">
          <label className="row sub">
            <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
            Apply category changes to every transaction from that merchant/person
          </label>
          {!adding && <button className="primary" onClick={() => setAdding(true)}>+ Add transaction</button>}
        </div>
      </div>
      {adding && (
        <div style={{ marginBottom: 16 }}>
          <AddTransaction accounts={accounts.filter((a) => a.active)} cats={cats} people={people}
                          onAdded={reload} onClose={() => setAdding(false)} />
        </div>
      )}
      <div className="filters">
        <input placeholder="Search description, payee, notes" value={search} onChange={(e) => setSearch(e.target.value)}
               style={{ width: 260 }} />
        <select value={f.month || ""} onChange={(e) => set("month", e.target.value)}>
          <option value="">All months</option>
          {months.map((m) => <option key={m} value={m}>{monthLabel(m, true)}</option>)}
        </select>
        <select value={f.account_id || ""} onChange={(e) => set("account_id", e.target.value)}>
          <option value="">All accounts</option>
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <CategorySelect className="" categories={cats} value={f.category} allowEmpty="All categories"
                        onChange={(v) => set("category", v)} />
        <select value={f.kind || ""} onChange={(e) => set("kind", e.target.value)}>
          <option value="">All types</option>
          {Object.entries(KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        {params.toString() && <button className="ghost" onClick={() => { setSearch(""); setParams({}); }}>Clear</button>}
      </div>
      <Card flush>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Date</th><th>Description</th><th>Account</th><th>Category</th><th>Type</th>
                <th className="num">Amount</th><th></th>
              </tr>
            </thead>
            <tbody>
              {items.map((t) => (
                <Fragment key={t.id}>
                  <tr style={t.excluded ? { opacity: 0.45 } : undefined}>
                    <td style={{ whiteSpace: "nowrap" }}>{dateLabel(t.date)}</td>
                    <td className="desc">
                      <div className="cp">
                        {titleCase(t.counterparty) || "—"}
                        {t.person && t.iou ? <span className="pill" style={{ marginLeft: 6 }}>IOU</span> : null}
                        {t.split_total ? <span className="pill" style={{ marginLeft: 6 }}>split {inr(t.split_total)}</span> : null}
                        {t.channel === "MANUAL" && <span className="pill user" style={{ marginLeft: 6 }} title="Added by you">manual</span>}
                      </div>
                      <div className="raw" title={t.description}>{t.channel} · {t.description.replace(/\n/g, " ")}</div>
                      {t.notes && <div className="raw" style={{ color: "var(--text-2)" }}>📝 {t.notes}</div>}
                    </td>
                    <td className="muted" style={{ whiteSpace: "nowrap" }}>{t.account}</td>
                    <td>
                      <CategorySelect categories={cats} value={t.category}
                                      onChange={(v) => patch(t, { category: v, apply_to_counterparty: remember })} />
                      {t.cat_source === "llm" && <span className="pill" title="Categorized by Claude">AI</span>}
                    </td>
                    <td><KindPill kind={t.kind} /></td>
                    <td className="num"><Amount value={t.amount} /></td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      {t.kind === "p2p" && (
                        <button className="ghost" title="Count toward this person's balance (lent / borrowed) instead of spending"
                                onClick={() => patch(t, { iou: !t.iou })}>{t.iou ? "Un-IOU" : "IOU"}</button>
                      )}
                      {t.amount < 0 && t.kind === "expense" && (
                        <button className="ghost" onClick={() => setSplitFor(splitFor === t.id ? null : t.id)}>Split</button>
                      )}
                      {t.channel === "MANUAL" ? (
                        <button className="ghost" onClick={async () => {
                          if (confirm(`Delete this ${inr(Math.abs(t.amount))} transaction you added?`)) {
                            await api.del(`/api/transactions/${t.id}`); reload();
                          }
                        }}>Delete</button>
                      ) : (
                        <button className="ghost" title={t.excluded ? "Include in reports" : "Exclude from reports"}
                                onClick={() => patch(t, { excluded: !t.excluded })}>{t.excluded ? "Include" : "Hide"}</button>
                      )}
                    </td>
                  </tr>
                  {splitFor === t.id && (
                    <tr>
                      <td colSpan={7}>
                        <SplitEditor txn={t} people={people} onDone={() => { setSplitFor(null); reload(); }} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
          {!items.length && <div className="empty">No transactions match.</div>}
        </div>
      </Card>
    </>
  );
}
