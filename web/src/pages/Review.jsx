import { useState } from "react";
import { Link } from "react-router-dom";
import { api, qs, useApi } from "../api";
import { Card, CategorySelect, Empty, useToast } from "../components/ui";
import { dateLabel, inr, titleCase } from "../format";

function UnknownRow({ u, cats, onDone }) {
  const [cat, setCat] = useState("");
  const assign = async (body) => {
    await api.post("/api/review", { counterparty: u.counterparty, category: cat || "Uncategorized", ...body });
    onDone(`${titleCase(u.counterparty)} saved. Future transactions will be categorized automatically.`);
  };
  return (
    <tr>
      <td className="desc">
        <div className="cp">{titleCase(u.counterparty) || "(no payee)"}</div>
        <div className="raw" title={u.sample}>{u.sample}</div>
      </td>
      <td className="num">{u.n}</td>
      <td className="num">{inr(u.total)}</td>
      <td className="muted">{dateLabel(u.last_date)}</td>
      <td>
        <div className="row">
          <CategorySelect categories={cats} value={cat} onChange={setCat} allowEmpty="Choose category…" />
          <button className="primary" disabled={!cat || !u.counterparty} onClick={() => assign({})}>Save</button>
          <button className="ghost" disabled={!u.counterparty} onClick={() => assign({ as_person: true })}
                  title="This is an individual (friend, family, landlord…)">It's a person</button>
        </div>
      </td>
    </tr>
  );
}

function PersonRow({ p, cats, onDone }) {
  const [cat, setCat] = useState("");
  return (
    <tr>
      <td className="cp">{titleCase(p.name)}</td>
      <td className="num">{p.n}</td>
      <td className="num">{inr(p.total)}</td>
      <td className="muted">{dateLabel(p.last_date)}</td>
      <td>
        <div className="row">
          <button onClick={async () => { await api.patch(`/api/people/${p.id}`, { relation: "friend", track_balance: true }); onDone("Tracking balance with " + titleCase(p.name)); }}
                  title="Money sent/received counts as lent/borrowed, not spending">Friend/family: track balance</button>
          <button onClick={async () => { await api.patch(`/api/people/${p.id}`, { relation: "other", track_balance: false }); onDone("Saved"); }}
                  title="e.g. paid a house help, tutor, or landlord: counts as spending">Person I pay</button>
          <span className="muted">or shop:</span>
          <CategorySelect categories={cats} value={cat} onChange={setCat} allowEmpty="Category…" />
          <button disabled={!cat} onClick={async () => { await api.post(`/api/people/${p.id}/not-a-person`, { category: cat }); onDone("Saved as a merchant"); }}>
            Save
          </button>
        </div>
      </td>
    </tr>
  );
}

export default function Review({ onChange }) {
  const { data, reload } = useApi("/api/review");
  const llmOn = !!useApi("/api/settings").data?.settings.llm_enabled;
  const cats = useApi("/api/categories").data || [];
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const done = (msg) => { toast(msg); reload(); onChange?.(); };
  const askClaude = async () => {
    setBusy(true);
    try {
      const r = await api.post("/api/llm/categorize");
      done(r.asked ? `Claude looked at ${r.asked} payees and learned ${r.learned}.` : "Nothing for Claude to categorize.");
    } catch (e) { toast(e.message); }
    setBusy(false);
  };
  if (!data) return null;
  const empty = !data.unknown.length && !data.people.length;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Review</h1>
          <div className="sub">Teach the app once per payee. Every future statement is categorized automatically.</div>
        </div>
        {llmOn && <button onClick={askClaude} disabled={busy}>{busy ? "Asking Claude…" : "Auto-categorize with Claude"}</button>}
      </div>
      {empty && <Empty title="All caught up">Every transaction has a category.</Empty>}
      {!!data.unknown.length && (
        <Card title={`Uncategorized payees (${data.unknown.length})`} flush>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Payee</th><th className="num">Txns</th><th className="num">Net</th><th>Last</th><th></th></tr></thead>
              <tbody>{data.unknown.map((u) => <UnknownRow key={u.counterparty} u={u} cats={cats} onDone={done} />)}</tbody>
            </table>
          </div>
        </Card>
      )}
      {!!data.people.length && (
        <div style={{ marginTop: 16 }}>
          <Card title={`Who are these people? (${data.people.length})`} flush
                extra={<span className="sub">UPI names that look like individuals. Small vendors often show up here too.</span>}>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Name</th><th className="num">Txns</th><th className="num">Net</th><th>Last</th><th></th></tr></thead>
                <tbody>{data.people.map((p) => <PersonRow key={p.id} p={p} cats={cats} onDone={done} />)}</tbody>
              </table>
            </div>
          </Card>
          <div className="sub" style={{ marginTop: 8 }}>
            See everyone on the <Link to="/people">People</Link> page, or <Link to={`/transactions${qs({ kind: "p2p" })}`}>all person payments</Link>.
          </div>
        </div>
      )}
    </>
  );
}
