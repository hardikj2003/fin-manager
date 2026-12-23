import { useState } from "react";
import { Link } from "react-router-dom";
import { api, useApi } from "../api";
import { Card, Empty, HBars, Stat, useToast } from "../components/ui";
import { ASSET_LABEL, dateLabel, inr, pct } from "../format";

const MANUAL_TYPES = ["fd", "ppf", "epf", "nps", "gold", "stock", "mf", "other"];

function AddAsset({ onAdded }) {
  const [f, setF] = useState({ asset_type: "fd", name: "" });
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const num = (v) => (v === "" || v === undefined ? null : +v);
  const submit = async () => {
    await api.post("/api/holdings", {
      ...f, units: num(f.units), invested: num(f.invested), value: num(f.value), price: num(f.price),
      interest_rate: num(f.interest_rate), start_date: f.start_date || null, maturity_date: f.maturity_date || null,
    });
    setF({ asset_type: f.asset_type, name: "" });
    onAdded();
  };
  const isFd = f.asset_type === "fd";
  return (
    <div className="form">
      <label>Type
        <select value={f.asset_type} onChange={set("asset_type")}>
          {MANUAL_TYPES.map((t) => <option key={t} value={t}>{ASSET_LABEL[t]}</option>)}
        </select>
      </label>
      <label>Name<input value={f.name} onChange={set("name")} placeholder={isFd ? "HDFC FD 2027" : "EPF balance"} /></label>
      <label>{isFd ? "Principal" : "Invested"}<input type="number" value={f.invested || ""} onChange={set("invested")} /></label>
      {isFd ? (
        <>
          <label>Interest % p.a.<input type="number" step="0.01" value={f.interest_rate || ""} onChange={set("interest_rate")} /></label>
          <label>Start date<input type="date" value={f.start_date || ""} onChange={set("start_date")} /></label>
          <label>Maturity<input type="date" value={f.maturity_date || ""} onChange={set("maturity_date")} /></label>
        </>
      ) : (
        <label>Current value<input type="number" value={f.value || ""} onChange={set("value")} /></label>
      )}
      {f.asset_type === "stock" && <label>NSE symbol<input value={f.symbol || ""} onChange={set("symbol")} placeholder="INFY" /></label>}
      {["stock", "gold"].includes(f.asset_type) && <label>Units / grams<input type="number" value={f.units || ""} onChange={set("units")} /></label>}
      <button className="primary" disabled={!f.name} onClick={submit}>Add asset</button>
    </div>
  );
}

function Contribution({ h, onDone }) {
  const [amt, setAmt] = useState("");
  const [d, setD] = useState(new Date().toISOString().slice(0, 10));
  return (
    <span className="row">
      <input type="date" value={d} onChange={(e) => setD(e.target.value)} />
      <input type="number" placeholder="Deposit ₹" style={{ width: 100 }} value={amt} onChange={(e) => setAmt(e.target.value)} />
      <button disabled={!amt} onClick={async () => { await api.post(`/api/holdings/${h.id}/contributions`, { date: d, amount: +amt }); setAmt(""); onDone(); }}>Add</button>
    </span>
  );
}

export default function Investments() {
  const { data, reload } = useApi("/api/investments");
  const [busy, setBusy] = useState(false);
  const [showAdd, setShowAdd] = useState(false);
  const [contribFor, setContribFor] = useState(null);
  const toast = useToast();
  if (!data) return null;
  const refresh = async () => {
    setBusy(true);
    try {
      const r = await api.post("/api/investments/refresh");
      toast(`Updated ${r.updated} prices${r.failed.length ? `; ${r.failed.length} not found` : ""}`);
      reload();
    } catch (e) { toast(e.message); }
    setBusy(false);
  };
  const del = async (h) => { if (confirm(`Delete ${h.name}?`)) { await api.del(`/api/holdings/${h.id}`); reload(); } };
  const gainPct = data.total_invested ? data.total_gain / data.total_invested : null;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Investments</h1>
          <div className="sub">
            Import your CAMS/KFintech CAS (mutual funds), NSDL/CDSL CAS (stocks) or broker tradebook on the{" "}
            <Link to="/imports">Import</Link> page. Add FDs, PPF, EPF and gold here.
          </div>
        </div>
        <div className="row">
          <button onClick={() => setShowAdd(!showAdd)}>{showAdd ? "Close" : "Add asset"}</button>
          <button className="primary" onClick={refresh} disabled={busy}>{busy ? "Refreshing…" : "Refresh prices"}</button>
        </div>
      </div>
      {showAdd && <Card title="Add a manual asset" className="" ><AddAsset onAdded={() => { reload(); toast("Asset added"); }} /></Card>}
      <div className="grid g4" style={{ margin: "16px 0" }}>
        <Stat label="Current value" value={inr(data.total_value)} />
        <Stat label="Invested" value={inr(data.total_invested)} />
        <Stat label="Gain" value={inr(data.total_gain)} delta={gainPct !== null ? pct(gainPct, 1) : null}
              deltaGood={(data.total_gain || 0) >= 0}
              sub={data.value_without_cost > 0 ? `excludes ${inr(data.value_without_cost)} with no cost data` : undefined} />
        <Stat label="XIRR" value={data.xirr === null ? "—" : pct(data.xirr, 1)}
              sub={data.xirr === null ? "needs purchase dates (tradebook or CAMS CAS)"
                : data.xirr_basis < data.total_value - 1 ? `covers ${inr(data.xirr_basis)} of ${inr(data.total_value)}; add tradebooks for the rest`
                : "annualized, from cash flows"} />
      </div>
      {!data.holdings.length ? (
        <Empty title="No investments yet">Import a CAS statement or add an asset to start tracking.</Empty>
      ) : (
        <div className="grid g3">
          <Card title="Allocation">
            <HBars items={data.allocation} label={(a) => ASSET_LABEL[a.asset_type] || a.asset_type} value={(a) => a.value} />
          </Card>
          <Card title="Holdings" className="span2" flush>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Holding</th><th className="num">Units</th><th className="num">Invested</th>
                    <th className="num">Value</th><th className="num">Gain</th><th className="num">XIRR</th><th></th>
                  </tr>
                </thead>
                <tbody>
                  {data.holdings.map((h) => (
                    <tr key={h.id}>
                      <td className="desc">
                        <div className="cp">{h.name}</div>
                        <div className="raw">
                          {ASSET_LABEL[h.asset_type]}{h.folio ? ` · ${h.folio}` : ""}{h.tax_tag ? ` · ${h.tax_tag}` : ""}
                          {h.price_date ? ` · as of ${dateLabel(h.price_date)}` : ""}
                          {h.maturity_date ? ` · matures ${dateLabel(h.maturity_date)}` : ""}
                        </div>
                        {contribFor === h.id && <Contribution h={h} onDone={() => { setContribFor(null); reload(); }} />}
                      </td>
                      <td className="num">{h.units ? h.units.toLocaleString("en-IN", { maximumFractionDigits: 3 }) : "—"}</td>
                      <td className="num">{inr(h.invested)}</td>
                      <td className="num">{inr(h.value)}</td>
                      <td className={`num ${h.gain > 0 ? "pos" : h.gain < 0 ? "up-bad" : ""}`}>{h.gain === null ? "—" : inr(h.gain)}</td>
                      <td className="num">{h.xirr === null ? "—" : pct(h.xirr, 1)}</td>
                      <td style={{ whiteSpace: "nowrap" }}>
                        {["ppf", "nps", "epf"].includes(h.asset_type) && h.source === "manual" &&
                          <button className="ghost" onClick={() => setContribFor(contribFor === h.id ? null : h.id)}>+ deposit</button>}
                        {h.source === "manual" && <button className="ghost" onClick={() => del(h)}>Delete</button>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
      )}
    </>
  );
}
