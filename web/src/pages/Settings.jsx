import { useEffect, useState } from "react";
import { api, useApi } from "../api";
import { Card, useToast } from "../components/ui";
import { dateLabel, titleCase } from "../format";

const SLOT_LABEL = {
  hsbc: "HSBC statements", kotak: "Kotak savings", kotak_cc: "Kotak credit card", yes: "Yes Bank savings",
  yes_cc: "Yes Bank credit card", cas: "CAS (CAMS/KFin/NSDL/CDSL), usually your PAN", default: "Any other PDF",
};

function SecretRow({ slot, label, isSet, onSaved }) {
  const [v, setV] = useState("");
  const save = async (value) => { await api.put("/api/secrets", { slot, value }); setV(""); onSaved(); };
  return (
    <div className="row" style={{ justifyContent: "space-between", padding: "6px 0", borderBottom: "1px solid var(--border)" }}>
      <span>{label} {isSet ? <span className="status good">saved in Keychain</span> : <span className="status">not set</span>}</span>
      <span className="row">
        <input type="password" autoComplete="new-password" placeholder={isSet ? "Replace…" : "Enter…"} value={v}
               onChange={(e) => setV(e.target.value)} />
        <button disabled={!v} onClick={() => save(v)}>Save</button>
        {isSet && <button className="ghost" onClick={() => save(null)}>Remove</button>}
      </span>
    </div>
  );
}

function AccountRow({ a, onChange }) {
  const [open, setOpen] = useState(false);
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  const [bal, setBal] = useState("");
  const toast = useToast();
  const save = async () => {
    await api.post(`/api/accounts/${a.id}/balance`, { date, balance: +bal });
    toast(`${a.name}: balance set to ₹${(+bal).toLocaleString("en-IN")} as of ${date}`);
    setOpen(false); setBal(""); onChange();
  };
  return (
    <div style={{ padding: "6px 0", borderBottom: "1px solid var(--border)" }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <span>{a.name} <span className="muted">{a.number_hint ? `••${a.number_hint}` : ""} · {a.type.replace("_", " ")}</span></span>
        <span className="row">
          <span className="num muted">{a.balance === null ? "no balance yet" :
            `₹${a.balance.toLocaleString("en-IN")}${a.type === "credit_card" ? " due" : ""}`}</span>
          <button className="ghost" onClick={() => setOpen(!open)}>{open ? "Cancel" : "Set balance"}</button>
          <label className="row muted">
            <input type="checkbox" checked={!!a.active}
                   onChange={async (e) => { await api.patch(`/api/accounts/${a.id}`, { active: e.target.checked }); onChange(); }} />
            active
          </label>
        </span>
      </div>
      {open && (
        <div className="row" style={{ marginTop: 6 }}>
          <span className="muted">{a.type === "credit_card" ? "Amount owed" : a.type === "cash" ? "Cash in your wallet" : "Closing balance"} as of</span>
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
          <input type="number" step="0.01" placeholder="₹" style={{ width: 130 }} value={bal} onChange={(e) => setBal(e.target.value)} />
          <button className="primary" disabled={bal === ""} onClick={save}>Save</button>
        </div>
      )}
    </div>
  );
}

function ListSetting({ label, help, value, onSave }) {
  const [v, setV] = useState(value.join(", "));
  useEffect(() => setV(value.join(", ")), [value]);
  return (
    <label style={{ display: "grid", gap: 4, marginBottom: 12 }}>
      <span>{label}</span>
      <span className="row">
        <input style={{ flex: 1 }} value={v} onChange={(e) => setV(e.target.value)} />
        <button onClick={() => onSave(v.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean))}>Save</button>
      </span>
      <span className="muted" style={{ fontSize: 12 }}>{help}</span>
    </label>
  );
}

const BACKUP_KIND = { daily: "daily", manual: "made by you", "before-restore": "before a restore", "before-upgrade": "before an update",
  "before-undo": "before undoing an import" };

function Backups() {
  const { data, error, reload } = useApi("/api/backups");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const items = data?.items || [];
  const run = async (fn) => {
    setBusy(true);
    try { await fn(); } catch (e) { toast(e.message); }
    setBusy(false);
  };
  const create = () => run(async () => { await api.post("/api/backups"); toast("Backup saved"); reload(); });
  const restore = (b) => {
    if (!confirm(`Replace your current data with the backup from ${dateLabel(b.date)}, ${b.time}? Your current data is backed up first, so you can go back.`)) return;
    run(async () => {
      await api.post("/api/backups/restore", { name: b.name });
      window.location.reload(); // every page's data has changed
    });
  };
  return (
    <Card title="Backups" className="span2"
          extra={<button className="primary" onClick={create} disabled={busy}>{busy ? "Working…" : "Back up now"}</button>}>
      <div className="sub" style={{ marginBottom: 8 }}>
        Saved automatically once a day while the app is running: the last 30, plus one for each older month. Backups cover
        everything in the app, but not the original statement files. {data?.path && <>Folder: <code>{data.path}</code></>}
      </div>
      {error && <div className="up-bad">Couldn't load backups: {error.message} <button className="ghost" onClick={reload}>Retry</button></div>}
      <div className="table-wrap" style={{ maxHeight: 280 }}>
        <table>
          <tbody>
            {items.map((b) => (
              <tr key={b.name}>
                <td>{dateLabel(b.date)}, {b.time}</td>
                <td><span className="pill">{BACKUP_KIND[b.kind]}</span></td>
                <td className="num muted">{Math.max(1, Math.round(b.size / 1024))} KB</td>
                <td><button className="ghost" disabled={busy} onClick={() => restore(b)}>Restore</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        {data && !items.length && <div className="muted">None yet. The first one is made once there is data to save.</div>}
      </div>
    </Card>
  );
}

export default function Settings() {
  const { data, reload } = useApi("/api/settings");
  const accounts = useApi("/api/accounts");
  const rules = useApi("/api/rules");
  const toast = useToast();
  if (!data) return null;
  const s = data.settings;
  const save = async (patch) => { await api.put("/api/settings", patch); toast("Saved"); reload(); };
  return (
    <>
      <div className="page-head"><h1>Settings</h1></div>
      <div className="grid g2">
        <Card title="Statement passwords">
          <div className="sub" style={{ marginBottom: 8 }}>
            Stored in your macOS Keychain, not in the database. Each locked PDF is tried against all saved passwords.
          </div>
          {data.pdf_slots.map((slot) => (
            <SecretRow key={slot} slot={`pdf:${slot}`} label={SLOT_LABEL[slot] || slot} isSet={data.secrets[`pdf:${slot}`]} onSaved={reload} />
          ))}
        </Card>
        <Card title={s.llm_enabled ? "Claude (AI categorization & PDF reading)" : "Claude: off (fully offline)"}>
          <label className="row" style={{ marginBottom: 12 }}>
            <input type="checkbox" checked={!!s.llm_enabled} onChange={(e) => save({ llm_enabled: e.target.checked })} />
            Use Claude for payees no rule recognizes and for statement layouts the local parsers can't read
          </label>
          {!s.llm_enabled && <div className="sub" style={{ marginBottom: 12 }}>
            Nothing leaves this Mac. New payees wait in Review for you to categorize once. Only "Refresh prices" on
            the Investments page uses the internet, and only when you click it.
          </div>}
          <SecretRow slot="anthropic_api_key" label="Anthropic API key" isSet={data.secrets.anthropic_api_key} onSaved={reload} />
          <label style={{ display: "grid", gap: 4, marginTop: 12 }}>
            <span>Model</span>
            <select value={s.llm_model} onChange={(e) => save({ llm_model: e.target.value })}>
              <option value="claude-opus-5-5">Claude Opus 5.5 (most accurate)</option>
              <option value="claude-sonnet-5-5">Claude Sonnet 5.5</option>
              <option value="claude-haiku-5-5">Claude Haiku 5.5 (cheapest)</option>
            </select>
          </label>
          <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
            What's sent: payee names, amounts and narration text, and the statement PDF itself only when the local parser
            fails. Learned answers are saved as rules, so each payee is asked about once.
          </div>
        </Card>
        <Card title="About you">
          <ListSetting label="Your names as they appear on statements" value={s.self_names}
                       help="Transfers to or from these names are treated as moving your own money, not spending."
                       onSave={(v) => save({ self_names: v })} />
          <ListSetting label="Employer names" value={s.employers}
                       help="Credits from these are counted as salary." onSave={(v) => save({ employers: v })} />
          <label style={{ display: "grid", gap: 4 }}>
            <span>Large payment alert threshold (₹)</span>
            <input type="number" defaultValue={s.large_txn_threshold}
                   onBlur={(e) => +e.target.value !== s.large_txn_threshold && save({ large_txn_threshold: +e.target.value })} />
          </label>
          <label className="row" style={{ marginTop: 12 }}>
            <input type="checkbox" checked={!!s.notify} onChange={(e) => save({ notify: e.target.checked })} />
            macOS notification after each automatic import
          </label>
        </Card>
        <Card title="Accounts">
          {(accounts.data || []).map((a) => (
            <AccountRow key={a.id} a={a} onChange={accounts.reload} />
          ))}
          <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
            New banks and cards are added automatically when their first statement is imported. "Set balance" records a
            closing balance yourself (for a card: the amount you owe); later transactions roll it forward.
            For Cash, enter what's in your wallet: if it's less than expected, the gap is recorded as "Unlogged Cash" spending.
          </div>
        </Card>
        <Backups />
        <Card title="Learned rules" className="span2">
          <div className="sub" style={{ marginBottom: 8 }}>From your corrections (you) and Claude (AI). Delete one to re-categorize that payee.</div>
          <div className="table-wrap" style={{ maxHeight: 360 }}>
            <table>
              <thead><tr><th>Payee</th><th>Category</th><th>Source</th><th></th></tr></thead>
              <tbody>
                {(rules.data || []).map((r) => (
                  <tr key={r.id}>
                    <td>{titleCase(r.pattern)}</td><td>{r.category}</td>
                    <td><span className={`pill ${r.source}`}>{r.source === "llm" ? "AI" : "you"}</span></td>
                    <td><button className="ghost" onClick={async () => { await api.del(`/api/rules/${r.id}`); rules.reload(); }}>Delete</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!rules.data?.length && <div className="muted">None yet.</div>}
          </div>
        </Card>
      </div>
    </>
  );
}
