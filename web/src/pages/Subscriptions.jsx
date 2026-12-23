import { Link } from "react-router-dom";
import { api, qs, useApi } from "../api";
import { Card, Empty, Stat } from "../components/ui";
import { dateLabel, inr } from "../format";

const STATUS = { active: "good", lapsed: "warning", cancelled: "", ignored: "" };

export default function Subscriptions() {
  const { data, reload } = useApi("/api/subscriptions");
  if (!data) return null;
  const set = async (s, body) => { await api.patch(`/api/subscriptions/${s.id}`, body); reload(); };
  const software = data.items.filter((i) => i.status === "active" && i.category === "Subscriptions & Software");
  const hikes = data.items.filter((i) => i.prev_amount && i.last_amount > i.prev_amount * 1.05);
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Subscriptions & recurring</h1>
          <div className="sub">Detected from repeated charges to the same payee at a regular interval.</div>
        </div>
      </div>
      <div className="grid g4" style={{ marginBottom: 16 }}>
        <Stat label="Recurring per month" value={inr(data.monthly_total)} sub={`${inr(data.yearly_total)} a year`} />
        <Stat label="Software & streaming" value={inr(software.reduce((s, i) => s + i.monthly, 0))}
              sub={`${software.length} active`} />
        <Stat label="Price increases" value={hikes.length} sub={hikes.map((h) => h.name).join(", ") || "none"} />
        <Stat label="Lapsed" value={data.items.filter((i) => i.status === "lapsed").length}
              sub="expected charge didn't arrive" />
      </div>
      {!data.items.length ? (
        <Empty title="Nothing recurring yet">Subscriptions show up after the same payee charges you 2–3 times at a steady interval.</Empty>
      ) : (
        <Card flush>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Payee</th><th>Category</th><th>Cadence</th><th className="num">Last charge</th>
                  <th className="num">Per month</th><th>Next expected</th><th>Status</th><th></th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((s) => {
                  const hike = s.prev_amount && s.last_amount > s.prev_amount * 1.05;
                  return (
                    <tr key={s.id} style={s.status === "ignored" ? { opacity: 0.5 } : undefined}>
                      <td><Link to={`/transactions${qs({ search: s.key })}`}>{s.name}</Link>
                        <div className="muted" style={{ fontSize: 12 }}>{s.occurrences} charges</div></td>
                      <td className="muted">{s.category}</td>
                      <td>{s.cadence}</td>
                      <td className="num">
                        {inr(s.last_amount)}
                        {hike && <div className="up-bad" style={{ fontSize: 12 }}>▲ from {inr(s.prev_amount)}</div>}
                      </td>
                      <td className="num">{inr(s.monthly)}</td>
                      <td>{s.status === "active" ? dateLabel(s.next_date) : "—"}</td>
                      <td><span className={`status ${STATUS[s.status]}`}>{s.status}</span></td>
                      <td style={{ whiteSpace: "nowrap" }}>
                        {!s.user_confirmed && s.status === "active" &&
                          <button className="ghost" onClick={() => set(s, { user_confirmed: true })}>Confirm</button>}
                        {s.status !== "cancelled" &&
                          <button className="ghost" onClick={() => set(s, { status: "cancelled" })}>I cancelled it</button>}
                        {s.status !== "ignored" ?
                          <button className="ghost" onClick={() => set(s, { status: "ignored" })}>Not recurring</button> :
                          <button className="ghost" onClick={() => set(s, { status: "active" })}>Restore</button>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </>
  );
}
