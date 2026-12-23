import { createContext, useCallback, useContext, useState } from "react";
import { inr, KIND_LABEL } from "../format";

export function Card({ title, extra, children, className = "", flush = false }) {
  return (
    <section className={`card ${flush ? "flush" : ""} ${className}`}>
      {(title || extra) && (
        <div className="card-head" style={flush ? { padding: "14px 16px 0" } : undefined}>
          {title && <h2>{title}</h2>}
          {extra}
        </div>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, delta, deltaGood, sub }) {
  return (
    <div className="card stat">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {delta !== undefined && delta !== null && (
        <div className="delta">
          <span className={deltaGood === undefined ? "" : deltaGood ? "up-good" : "up-bad"}>{delta}</span>
          {sub && <span className="muted"> {sub}</span>}
        </div>
      )}
      {delta === undefined && sub && <div className="delta muted">{sub}</div>}
    </div>
  );
}

export function Empty({ title, children }) {
  return (
    <div className="empty">
      <h2>{title}</h2>
      <div>{children}</div>
    </div>
  );
}

/** Horizontal bars for magnitude comparisons (single hue, sorted, labelled). */
export function HBars({ items, label = (i) => i.name, value = (i) => i.value, onClick, color = "var(--s1)" }) {
  const max = Math.max(1, ...items.map(value));
  return (
    <div>
      {items.map((i, k) => (
        <div className="hbar-row" key={k} onClick={onClick ? () => onClick(i) : undefined}
             style={onClick ? { cursor: "pointer" } : undefined} title={`${label(i)}: ${inr(value(i))}`}>
          <div className="name">{label(i)}</div>
          <div className="track"><div className="fill" style={{ width: `${(value(i) / max) * 100}%`, background: color }} /></div>
          <div className="num">{inr(value(i))}</div>
        </div>
      ))}
    </div>
  );
}

export function Progress({ value, warnAt = 0.8 }) {
  const v = Math.max(0, value || 0);
  const cls = v >= 1 ? "critical" : v >= warnAt ? "warning" : "";
  return (
    <div className="bar-track" title={`${Math.round(v * 100)}%`}>
      <div className={`bar-fill ${cls}`} style={{ width: `${Math.min(100, v * 100)}%` }} />
    </div>
  );
}

export function Amount({ value }) {
  return <span className={`num ${value > 0 ? "pos" : "neg"}`}>{value > 0 ? "+" : ""}{inr(value, true)}</span>;
}

export function KindPill({ kind }) {
  return <span className="pill">{KIND_LABEL[kind] || kind}</span>;
}

export function CategorySelect({ categories, value, onChange, className = "inline", allowEmpty }) {
  const groups = {};
  for (const c of categories || []) (groups[c.grp] ||= []).push(c);
  return (
    <select className={className} value={value || ""} onChange={(e) => onChange(e.target.value)}>
      {allowEmpty && <option value="">{allowEmpty}</option>}
      {Object.entries(groups).map(([g, cs]) => (
        <optgroup label={g} key={g}>
          {cs.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
        </optgroup>
      ))}
    </select>
  );
}

const ToastCtx = createContext(() => {});
export function ToastProvider({ children }) {
  const [msg, setMsg] = useState(null);
  const show = useCallback((m) => {
    setMsg(m);
    clearTimeout(window.__toastT);
    window.__toastT = setTimeout(() => setMsg(null), 3500);
  }, []);
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {msg && <div className="toast" role="status">{msg}</div>}
    </ToastCtx.Provider>
  );
}
export const useToast = () => useContext(ToastCtx);

export function ChartTooltip({ active, payload, label, labelFormat = (l) => l, valueFormat = inr }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="tooltip">
      <div className="t">{labelFormat(label)}</div>
      {payload.map((p) => (
        <div className="r" key={p.dataKey}>
          <span><span className="sw" style={{ background: p.color || p.stroke || p.fill }} />{p.name}</span>
          <span className="num">{valueFormat(p.value)}</span>
        </div>
      ))}
    </div>
  );
}

export function Legend({ items }) {
  return (
    <div className="legend">
      {items.map((i) => (
        <span key={i.label}><span className="sw" style={{ background: i.color }} />{i.label}</span>
      ))}
    </div>
  );
}
