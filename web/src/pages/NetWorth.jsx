import { useState } from "react";
import { api, useApi } from "../api";
import { NetWorthChart } from "../components/charts";
import { Card, Progress, Stat } from "../components/ui";
import { dateLabel, inr, pct } from "../format";

function GoalForm({ holdings, initial, onSaved, onCancel }) {
  const [g, setG] = useState(initial || { name: "", target_amount: "", target_date: "", saved_manual: 0, linked_holdings: [] });
  const save = async () => {
    const body = { ...g, target_amount: +g.target_amount, saved_manual: +g.saved_manual || 0, target_date: g.target_date || null };
    if (g.id) await api.put(`/api/goals/${g.id}`, body); else await api.post("/api/goals", body);
    onSaved();
  };
  const toggle = (id) => setG({ ...g, linked_holdings: g.linked_holdings.includes(id)
    ? g.linked_holdings.filter((x) => x !== id) : [...g.linked_holdings, id] });
  return (
    <div>
      <div className="form">
        <label>Goal<input value={g.name} onChange={(e) => setG({ ...g, name: e.target.value })} placeholder="Emergency fund" /></label>
        <label>Target ₹<input type="number" value={g.target_amount} onChange={(e) => setG({ ...g, target_amount: e.target.value })} /></label>
        <label>By<input type="date" value={g.target_date || ""} onChange={(e) => setG({ ...g, target_date: e.target.value })} /></label>
        <label>Already saved elsewhere ₹<input type="number" value={g.saved_manual} onChange={(e) => setG({ ...g, saved_manual: e.target.value })} /></label>
      </div>
      {!!holdings.length && (
        <div style={{ marginTop: 10 }}>
          <h3>Count these investments toward it</h3>
          <div className="row">
            {holdings.map((h) => (
              <label key={h.id} className="pill" style={{ cursor: "pointer" }}>
                <input type="checkbox" checked={g.linked_holdings.includes(h.id)} onChange={() => toggle(h.id)} />
                {h.name.slice(0, 40)} · {inr(h.value)}
              </label>
            ))}
          </div>
        </div>
      )}
      <div className="row" style={{ marginTop: 12 }}>
        <button className="primary" disabled={!g.name || !g.target_amount} onClick={save}>Save goal</button>
        <button className="ghost" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

export default function NetWorth() {
  const nw = useApi("/api/networth");
  const goals = useApi("/api/goals");
  const inv = useApi("/api/investments");
  const [editing, setEditing] = useState(null);
  const [loan, setLoan] = useState({ name: "", outstanding: "", emi: "" });
  if (!nw.data || !goals.data) return null;
  const c = nw.data.current;
  const history = nw.data.history;
  const first = history[0]?.net_worth;
  const addLoan = async () => {
    await api.post("/api/liabilities", { name: loan.name, outstanding: +loan.outstanding, emi: loan.emi ? +loan.emi : null });
    setLoan({ name: "", outstanding: "", emi: "" });
    nw.reload();
  };
  return (
    <>
      <div className="page-head"><h1>Net worth & goals</h1></div>
      <div className="grid g4" style={{ marginBottom: 16 }}>
        <Stat label="Net worth" value={inr(c.net_worth)}
              delta={history.length > 1 && first ? `${c.net_worth >= first ? "▲" : "▼"} ${inr(Math.abs(c.net_worth - first))}` : null}
              deltaGood={c.net_worth >= first} sub={history.length > 1 ? `since ${dateLabel(history[0].date)}` : ""} />
        <Stat label="Bank balances" value={inr(c.cash)} />
        <Stat label="Investments" value={inr(c.investments)} />
        <Stat label="Card dues + loans" value={inr(c.card_dues + c.loans)} sub={`${inr(c.card_dues)} on cards`} />
      </div>
      <div className="grid g3">
        <Card title="Net worth over time" className="span2">
          {history.length > 1 ? <NetWorthChart data={history} />
            : <div className="muted">The trend builds up as you import each month's statements.</div>}
        </Card>
        <Card title="Loans & other liabilities">
          {nw.data.liabilities.map((l) => (
            <div className="row" key={l.id} style={{ justifyContent: "space-between", padding: "4px 0" }}>
              <span>{l.name}{l.emi ? <span className="muted"> · EMI {inr(l.emi)}</span> : null}</span>
              <span className="row"><span className="num">{inr(l.outstanding)}</span>
                <button className="ghost" onClick={async () => { await api.del(`/api/liabilities/${l.id}`); nw.reload(); }}>✕</button></span>
            </div>
          ))}
          <div className="form" style={{ marginTop: 10 }}>
            <label>Name<input value={loan.name} onChange={(e) => setLoan({ ...loan, name: e.target.value })} placeholder="Car loan" /></label>
            <label>Outstanding<input type="number" value={loan.outstanding} onChange={(e) => setLoan({ ...loan, outstanding: e.target.value })} /></label>
            <button disabled={!loan.name || !loan.outstanding} onClick={addLoan}>Add</button>
          </div>
        </Card>
      </div>

      <div className="page-head" style={{ marginTop: 28 }}>
        <h1 style={{ fontSize: 18 }}>Goals</h1>
        {!editing && <button className="primary" onClick={() => setEditing({})}>New goal</button>}
      </div>
      {editing && (
        <Card title={editing.id ? "Edit goal" : "New goal"}>
          <GoalForm holdings={inv.data?.holdings || []} initial={editing.id ? editing : null}
                    onSaved={() => { setEditing(null); goals.reload(); }} onCancel={() => setEditing(null)} />
        </Card>
      )}
      <div className="grid g3" style={{ marginTop: 16 }}>
        {goals.data.map((g) => (
          <Card key={g.id} title={g.name}
                extra={<span className="row">
                  <button className="ghost" onClick={() => setEditing(g)}>Edit</button>
                  <button className="ghost" onClick={async () => { await api.del(`/api/goals/${g.id}`); goals.reload(); }}>Delete</button>
                </span>}>
            <div className="stat"><div className="value">{inr(g.saved)}</div>
              <div className="delta muted">of {inr(g.target_amount)} · {pct(g.progress)}</div></div>
            <div style={{ margin: "10px 0" }}><Progress value={g.progress} warnAt={2} /></div>
            {g.target_date && (
              <div className="sub">
                By {dateLabel(g.target_date)}. {g.needed_per_month > 0 ? `Save ${inr(g.needed_per_month)}/month to get there.` : "Target reached 🎉"}
              </div>
            )}
          </Card>
        ))}
        {!goals.data.length && !editing && <div className="muted">No goals yet. Try an emergency fund of 6× your monthly spending.</div>}
      </div>
    </>
  );
}
