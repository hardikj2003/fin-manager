import { useState } from "react";
import { api, qs, useApi } from "../api";
import { Card, Progress, Stat } from "../components/ui";
import { inr, pct } from "../format";

const SECTION_LABEL = {
  "80C": "80C: ELSS, PPF, EPF, life insurance, tuition, home-loan principal",
  "80D": "80D: health insurance premiums",
  "80CCD1B": "80CCD(1B): additional NPS contribution",
};

function ManualEntry({ fy, onAdded }) {
  const [e, setE] = useState({ section: "80C", amount: "", note: "" });
  return (
    <div className="form" style={{ marginTop: 12 }}>
      <label>Section
        <select value={e.section} onChange={(x) => setE({ ...e, section: x.target.value })}>
          {Object.keys(SECTION_LABEL).map((s) => <option key={s}>{s}</option>)}
        </select>
      </label>
      <label>Amount ₹<input type="number" value={e.amount} onChange={(x) => setE({ ...e, amount: x.target.value })} /></label>
      <label>Note<input value={e.note} onChange={(x) => setE({ ...e, note: x.target.value })} placeholder="EPF employee share" /></label>
      <button disabled={!e.amount} onClick={async () => { await api.post("/api/tax/entries", { fy, ...e, amount: +e.amount }); setE({ ...e, amount: "", note: "" }); onAdded(); }}>Add</button>
    </div>
  );
}

export default function Tax() {
  const [fy, setFy] = useState("");
  const { data, reload } = useApi(`/api/tax${qs({ fy })}`);
  if (!data) return null;
  const g = data.gains;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Tax · FY {data.fy}</h1>
          <div className="sub">{data.deductions.note}</div>
        </div>
        <select value={data.fy} onChange={(e) => setFy(e.target.value)}>
          {data.fys.map((f) => <option key={f} value={f}>FY {f}</option>)}
        </select>
      </div>

      <div className="grid g3">
        {data.deductions.sections.map((s) => (
          <Card key={s.section} title={s.section}>
            <div className="sub" style={{ marginBottom: 8 }}>{SECTION_LABEL[s.section]}</div>
            <div className="stat"><div className="value">{inr(s.total)}</div>
              <div className="delta muted">of {inr(s.limit)} limit · {inr(s.remaining)} left</div></div>
            <div style={{ margin: "10px 0" }}><Progress value={s.limit ? s.total / s.limit : 0} warnAt={2} /></div>
            {s.items.map((i, k) => (
              <div className="row" key={k} style={{ justifyContent: "space-between", fontSize: 13, padding: "2px 0" }}>
                <span className="muted">{i.source} · {i.label}</span>
                <span className="row"><span className="num">{inr(i.amount)}</span>
                  {i.id && <button className="ghost" onClick={async () => { await api.del(`/api/tax/entries/${i.id}`); reload(); }}>✕</button>}
                </span>
              </div>
            ))}
          </Card>
        ))}
      </div>
      <Card title="Add a deduction the statements can't see">
        <ManualEntry fy={data.fy} onAdded={reload} />
      </Card>

      <div className="grid g3" style={{ margin: "16px 0" }}>
        <Stat label="Short-term gains" value={inr(g.total_stcg)} />
        <Stat label="Long-term gains" value={inr(g.total_ltcg)} sub={`₹1.25L equity LTCG is exempt · ${inr(g.equity_ltcg_over_exemption)} above it`} />
        <Stat label="Realized entries" value={g.rows.length} />
      </div>
      <Card title="Capital gains" flush>
        {g.note && <div className="sub" style={{ padding: "0 16px 12px" }}>{g.note}</div>}
        <div className="table-wrap">
          <table>
            <thead><tr><th>Asset</th><th>Type</th><th className="num">STCG</th><th className="num">LTCG</th><th className="num">LTCG taxable</th></tr></thead>
            <tbody>
              {g.rows.map((r, i) => (
                <tr key={i}><td>{r.name}<div className="muted" style={{ fontSize: 12 }}>{r.asset}</div></td><td>{r.type}</td>
                  <td className="num">{inr(r.stcg)}</td><td className="num">{inr(r.ltcg)}</td><td className="num">{inr(r.ltcg_taxable)}</td></tr>
              ))}
            </tbody>
          </table>
          {!g.rows.length && <div className="empty">No realized gains this financial year.</div>}
        </div>
      </Card>

      <div style={{ marginTop: 16 }}>
        <Card title="Financial year summaries" flush>
          <table>
            <thead><tr><th>FY</th><th className="num">Income</th><th className="num">Spending</th><th className="num">Invested</th>
              <th className="num">Saved</th><th className="num">Savings rate</th></tr></thead>
            <tbody>
              {data.summaries.map((s) => (
                <tr key={s.fy}><td>{s.fy}</td><td className="num">{inr(s.income)}</td><td className="num">{inr(s.spending)}</td>
                  <td className="num">{inr(s.invested)}</td><td className="num">{inr(s.savings)}</td><td className="num">{pct(s.savings_rate)}</td></tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>
    </>
  );
}
