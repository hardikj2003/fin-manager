import { useState } from "react";
import { api, qs, useApi } from "../api";
import { Sparkline } from "../components/charts";
import { Card, Progress } from "../components/ui";
import { inr, monthLabel } from "../format";

function BudgetInput({ category, value, onSave }) {
  const [v, setV] = useState(value ?? "");
  return (
    <input type="number" placeholder="No limit" value={v} style={{ width: 110 }}
           onChange={(e) => setV(e.target.value)}
           onBlur={() => { if ((value ?? "") !== v) onSave(category, v ? +v : null); }}
           onKeyDown={(e) => e.key === "Enter" && e.target.blur()} />
  );
}

export default function Budgets() {
  const [month, setMonth] = useState("");
  const { data, reload } = useApi(`/api/budgets${qs({ month })}`);
  const months = useApi("/api/overview").data?.months || [];
  const cats = (useApi("/api/categories").data || []).filter((c) => ["expense", "p2p"].includes(c.kind));
  if (!data) return null;
  const budgets = Object.fromEntries(data.items.map((b) => [b.category, b]));
  const trend = Object.fromEntries(data.trend.series.map((s) => [s.category, s]));
  const save = async (category, monthly_limit) => { await api.put("/api/budgets", { category, monthly_limit }); reload(); };
  const totalBudget = data.items.reduce((s, b) => s + b.monthly_limit, 0);
  const totalSpent = data.items.reduce((s, b) => s + b.spent, 0);
  const rows = cats
    .map((c) => {
      const t = trend[c.name];
      const vals = t ? t.values : data.trend.months.map(() => 0);
      const prior = vals.slice(0, -1).filter((v) => v > 0);
      return { ...c, b: budgets[c.name], vals, avg: prior.length ? prior.reduce((a, b) => a + b, 0) / prior.length : 0,
               spent: vals[vals.length - 1] };
    })
    .sort((a, b) => (b.b ? 1 : 0) - (a.b ? 1 : 0) || b.avg + b.spent - (a.avg + a.spent));

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Budgets</h1>
          <div className="sub">
            {data.items.length ? `${inr(totalSpent)} of ${inr(totalBudget)} budgeted spent in ${monthLabel(data.month, true)}`
              : "Set a monthly limit for any category. You get an alert at 80% and at 100%."}
          </div>
        </div>
        <select value={data.month} onChange={(e) => setMonth(e.target.value)}>
          {months.map((m) => <option key={m} value={m}>{monthLabel(m, true)}</option>)}
        </select>
      </div>
      <Card flush>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Category</th><th>Last 6 months</th><th className="num">Avg / month</th>
                <th className="num">This month</th><th>Monthly limit</th><th style={{ width: 200 }}>Used</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.name}>
                  <td>{r.name}<div className="muted" style={{ fontSize: 12 }}>{r.grp}</div></td>
                  <td><Sparkline values={r.vals} /></td>
                  <td className="num">{inr(r.avg)}</td>
                  <td className="num">{inr(r.spent)}</td>
                  <td>
                    <BudgetInput key={`${r.name}-${r.b?.monthly_limit}`} category={r.name} value={r.b?.monthly_limit} onSave={save} />
                    {!r.b && r.avg > 0 && (
                      <button className="ghost" onClick={() => save(r.name, Math.ceil(r.avg / 500) * 500)}
                              title="Use your recent average, rounded up">use avg</button>
                    )}
                  </td>
                  <td>{r.b ? <><Progress value={r.b.pct} /><div className="muted" style={{ fontSize: 12 }}>{Math.round(r.b.pct * 100)}%</div></> : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}
