const inrFmt = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const inrFmt2 = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });

export const inr = (v, exact = false) => (v === null || v === undefined ? "—" : (exact ? inrFmt2 : inrFmt).format(v));

/** Compact Indian notation for axes: ₹1.2L, ₹3.4Cr, ₹12k */
export function inrShort(v) {
  if (v === null || v === undefined) return "—";
  const a = Math.abs(v);
  const s = v < 0 ? "-" : "";
  if (a >= 1e7) return `${s}₹${(a / 1e7).toFixed(a >= 1e8 ? 0 : 1)}Cr`;
  if (a >= 1e5) return `${s}₹${(a / 1e5).toFixed(a >= 1e6 ? 0 : 1)}L`;
  if (a >= 1e3) return `${s}₹${(a / 1e3).toFixed(a >= 1e4 ? 0 : 1)}k`;
  return `${s}₹${Math.round(a)}`;
}

export const pct = (v, d = 0) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(d)}%`);

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const monthLabel = (m, long = false) => {
  if (!m) return "";
  const [y, mm] = m.split("-");
  return long ? `${MONTHS[+mm - 1]} ${y}` : `${MONTHS[+mm - 1]} ’${y.slice(2)}`;
};
export const dateLabel = (d) => {
  if (!d) return "";
  const [y, m, dd] = d.split("-");
  return `${+dd} ${MONTHS[+m - 1]} ${y}`;
};

export const titleCase = (s) =>
  (s || "").toLowerCase().replace(/\b([a-z])/g, (c) => c.toUpperCase());

export const KIND_LABEL = {
  expense: "Expense", income: "Income", refund: "Refund", transfer: "Self transfer",
  cc_payment: "Card payment", investment: "Investment", p2p: "Person",
};

export const ASSET_LABEL = {
  mf: "Mutual funds", stock: "Stocks", etf: "ETFs", bond: "Bonds", fd: "Fixed deposits", ppf: "PPF",
  epf: "EPF", nps: "NPS", gold: "Gold", other: "Other",
};
