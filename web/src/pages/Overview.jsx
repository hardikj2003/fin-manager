import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, qs, useApi } from "../api";
import { CashflowChart, SavingsRateChart } from "../components/charts";
import { Card, Empty, HBars, Progress, Stat, useToast } from "../components/ui";
import { dateLabel, inr, monthLabel, pct, titleCase } from "../format";

function delta(cur, prev) {
  if (!prev) return null;
  const d = (cur - prev) / Math.abs(prev);
  return `${d >= 0 ? "▲" : "▼"} ${Math.abs(d * 100).toFixed(0)}%`;
}

export default function Overview() {
  const [month, setMonth] = useState("");
  const { data, reload } = useApi(`/api/overview${qs({ month })}`);
  const llmOn = !!useApi("/api/settings").data?.settings.llm_enabled;
  const [insight, setInsight] = useState(null);
  const [loadingInsight, setLoadingInsight] = useState(false);
  const toast = useToast();
  const nav = useNavigate();
  if (!data) return null;
  if (!data.months.length) {
    return (
      <Empty title="No statements yet">
        Drop your bank and card statements on the <Link to="/imports">Import</Link> page, or copy them into the
        inbox folder. They're picked up automatically.
      </Empty>
    );
  }
  const t = data.totals, p = data.previous;
  const getInsight = async () => {
    setLoadingInsight(true);
    try {
      setInsight((await api.get(`/api/insights?month=${data.month}`)).text);
    } catch (e) {
      toast(e.message);
    }
    setLoadingInsight(false);
  };
  const dismiss = async (id) => { await api.post(`/api/alerts/${id}/dismiss`); reload(); };
  const subs = data.subscriptions;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>{monthLabel(data.month, true)}</h1>
          <div className="sub">
            {t.n} transactions · statements through {dateLabel(data.accounts.map((a) => a.last_txn).filter(Boolean).sort().at(-1))}
          </div>
        </div>
        <div className="row">
          <select value={data.month} onChange={(e) => setMonth(e.target.value)}>
            {data.months.map((m) => <option key={m} value={m}>{monthLabel(m, true)}</option>)}
          </select>
          {llmOn && <button onClick={getInsight} disabled={loadingInsight}>{loadingInsight ? "Thinking…" : "AI summary"}</button>}
        </div>
      </div>

      <div className="grid g4" style={{ marginBottom: 16 }}>
        <Stat label="Income" value={inr(t.income)} delta={delta(t.income, p.income)} deltaGood={t.income >= p.income}
              sub="vs last month" />
        <Stat label="Spending" value={inr(t.spending)} delta={delta(t.spending, p.spending)}
              deltaGood={t.spending <= p.spending} sub="vs last month" />
        <Stat label="Savings rate" value={pct(t.savings_rate)} sub={`${inr(t.savings)} saved · ${inr(t.invested)} invested`} />
        <Stat label="Net worth" value={inr(data.networth.net_worth)}
              sub={`${inr(data.networth.cash)} cash · ${inr(data.networth.investments)} invested`} />
      </div>

      {insight && (
        <Card title="AI summary" extra={<button className="ghost" onClick={() => setInsight(null)}>Close</button>}
              className="span2">
          <div className="insights">{insight}</div>
        </Card>
      )}

      <div className="grid g3" style={{ marginTop: insight ? 16 : 0 }}>
        <Card title="Cash flow, last 12 months" className="span2">
          <CashflowChart data={data.cashflow} />
        </Card>
        <Card title="Needs attention" extra={<Link to="/review">Review</Link>}>
          {data.uncategorized.n > 0 && (
            <div className="alert">
              <div className="icon warning">!</div>
              <div className="msg">
                <Link to="/review">{data.uncategorized.n} uncategorized</Link> transactions ({inr(data.uncategorized.amount)})
              </div>
            </div>
          )}
          {data.fees > 0 && (
            <div className="alert">
              <div className="icon info">i</div>
              <div className="msg">{inr(data.fees)} paid in fees, forex markup and charges this month</div>
            </div>
          )}
          {data.alerts.map((a) => (
            <div className="alert" key={a.id}>
              <div className={`icon ${a.severity}`}>{a.severity === "critical" ? "!" : a.severity === "warning" ? "!" : "i"}</div>
              <div className="msg">{a.message}</div>
              <button className="ghost" onClick={() => dismiss(a.id)} aria-label="Dismiss">✕</button>
            </div>
          ))}
          {!data.alerts.length && !data.uncategorized.n && !data.fees && <div className="muted">All clear.</div>}
        </Card>
      </div>

      <div className="grid g3" style={{ marginTop: 16 }}>
        <Card title="Where the money went">
          {data.categories.length ? (
            <HBars items={data.categories} label={(c) => c.category} value={(c) => c.spent}
                   onClick={(c) => nav(`/transactions${qs({ month: data.month, category: c.category })}`)} />
          ) : <div className="muted">No spending this month.</div>}
        </Card>
        <Card title="Top merchants & people">
          <HBars items={data.merchants} label={(m) => titleCase(m.counterparty)} value={(m) => m.spent}
                 color="var(--s7)"
                 onClick={(m) => nav(`/transactions${qs({ month: data.month, search: m.counterparty })}`)} />
        </Card>
        <Card title="Budgets" extra={<Link to="/budgets">Edit</Link>}>
          {data.budgets.length ? data.budgets.map((b) => (
            <div key={b.category} style={{ marginBottom: 12 }}>
              <div className="row" style={{ justifyContent: "space-between", marginBottom: 4 }}>
                <span>{b.category}</span>
                <span className="num muted">{inr(b.spent)} / {inr(b.monthly_limit)}</span>
              </div>
              <Progress value={b.pct} />
            </div>
          )) : <div className="muted">No budgets yet. <Link to="/budgets">Set some</Link> to get overspend alerts.</div>}
        </Card>
      </div>

      <div className="grid g3" style={{ marginTop: 16 }}>
        <Card title="Subscriptions & recurring" extra={<Link to="/subscriptions">All</Link>}>
          <div className="stat" style={{ marginBottom: 10 }}>
            <div className="value">{inr(subs.monthly_total)}<span className="muted" style={{ fontSize: 13 }}> / month</span></div>
            <div className="delta muted">{inr(subs.yearly_total)} a year</div>
          </div>
          {subs.upcoming.slice(0, 5).map((s) => (
            <div className="row" key={s.id} style={{ justifyContent: "space-between", padding: "4px 0" }}>
              <span>{s.name}</span>
              <span className="muted num">{inr(s.last_amount)} · {dateLabel(s.next_date)}</span>
            </div>
          ))}
          {!subs.upcoming.length && <div className="muted">None detected yet. This needs 2–3 months of statements.</div>}
        </Card>
        <Card title="Savings rate">
          <SavingsRateChart data={data.cashflow.filter((m) => m.n > 0)} />
        </Card>
        <Card title="Accounts">
          <table>
            <tbody>
              {data.accounts.map((a) => (
                <tr key={a.id}>
                  <td>
                    <div>{a.name}</div>
                    <div className="muted" style={{ fontSize: 12 }}>
                      {a.type === "cash" ? (a.balance === null ? "no cash tracked yet" : "withdrawn minus logged spends")
                        : a.last_txn ? `up to ${dateLabel(a.last_txn)}` : "no statements yet"}
                    </div>
                  </td>
                  <td className="num">
                    {a.balance === null ? "—" : a.type === "credit_card" ? <span>{inr(a.balance)} due</span> : inr(a.balance)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>
    </>
  );
}
