import { Link } from "react-router-dom";
import { api, qs, useApi } from "../api";
import { Card, Empty, Stat } from "../components/ui";
import { dateLabel, inr, titleCase } from "../format";

export default function People() {
  const { data, reload } = useApi("/api/people");
  if (!data) return null;
  const tracked = data.filter((p) => p.track_balance || p.split_owed);
  const owedToMe = tracked.filter((p) => p.balance > 0).reduce((s, p) => s + p.balance, 0);
  const iOwe = tracked.filter((p) => p.balance < 0).reduce((s, p) => s - p.balance, 0);
  const toggle = async (p) => { await api.patch(`/api/people/${p.id}`, { track_balance: !p.track_balance }); reload(); };
  return (
    <>
      <div className="page-head">
        <div>
          <h1>People</h1>
          <div className="sub">Money sent to and received from individuals. Turn on balance tracking for friends and family you lend to or borrow from.</div>
        </div>
      </div>
      <div className="grid g3" style={{ marginBottom: 16 }}>
        <Stat label="Others owe you" value={inr(owedToMe)} sub={`${tracked.filter((p) => p.balance > 0).length} people`} />
        <Stat label="You owe" value={inr(iOwe)} sub={`${tracked.filter((p) => p.balance < 0).length} people`} />
        <Stat label="Sent to people (all time)" value={inr(data.reduce((s, p) => s + p.sent, 0))}
              sub={`${inr(data.reduce((s, p) => s + p.received, 0))} received`} />
      </div>
      {!data.length ? <Empty title="No person-to-person payments yet" /> : (
        <Card flush>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Person</th><th className="num">Sent</th><th className="num">Received</th>
                  <th className="num">Balance</th><th>Last</th><th>Track balance</th>
                </tr>
              </thead>
              <tbody>
                {data.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <Link to={`/transactions${qs({ person_id: p.id })}`}>{titleCase(p.name)}</Link>
                      {p.relation && <span className="pill" style={{ marginLeft: 6 }}>{p.relation}</span>}
                    </td>
                    <td className="num">{inr(p.sent)}</td>
                    <td className="num">{inr(p.received)}</td>
                    <td className="num">
                      {p.track_balance || p.split_owed ? (
                        p.balance === 0 ? <span className="muted">settled</span> :
                        p.balance > 0 ? <span className="pos">owes you {inr(p.balance)}</span> :
                        <span className="up-bad">you owe {inr(-p.balance)}</span>
                      ) : <span className="muted">—</span>}
                    </td>
                    <td className="muted">{dateLabel(p.last_date)}</td>
                    <td>
                      <label className="row">
                        <input type="checkbox" checked={!!p.track_balance} onChange={() => toggle(p)} />
                        <span className="muted" style={{ fontSize: 12 }}>{p.track_balance ? "lending/borrowing" : "counts as spending"}</span>
                      </label>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </>
  );
}
