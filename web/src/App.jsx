import { NavLink, Route, Routes } from "react-router-dom";
import { useApi } from "./api";
import Budgets from "./pages/Budgets";
import Imports from "./pages/Imports";
import Investments from "./pages/Investments";
import NetWorth from "./pages/NetWorth";
import Overview from "./pages/Overview";
import People from "./pages/People";
import Review from "./pages/Review";
import Settings from "./pages/Settings";
import Subscriptions from "./pages/Subscriptions";
import Tax from "./pages/Tax";
import Transactions from "./pages/Transactions";

export default function App() {
  const review = useApi("/api/review");
  const reviewCount = review.data ? review.data.unknown.length + review.data.people.length : 0;
  const nav = [
    ["/", "Overview"],
    ["/transactions", "Transactions"],
    ["/review", "Review", reviewCount],
    null,
    ["/subscriptions", "Subscriptions"],
    ["/budgets", "Budgets"],
    ["/people", "People"],
    null,
    ["/investments", "Investments"],
    ["/networth", "Net worth & goals"],
    ["/tax", "Tax"],
    null,
    ["/imports", "Import statements"],
    ["/settings", "Settings"],
  ];
  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand"><span className="dot" />Fin Manager</div>
        <nav className="nav">
          {nav.map((n, i) =>
            n === null ? <div className="sep" key={i} /> : (
              <NavLink key={n[0]} to={n[0]} end={n[0] === "/"}>
                <span>{n[1]}</span>
                {n[2] ? <span className="badge">{n[2]}</span> : null}
              </NavLink>
            ))}
        </nav>
      </aside>
      <main className="main">
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/transactions" element={<Transactions />} />
          <Route path="/review" element={<Review onChange={review.reload} />} />
          <Route path="/subscriptions" element={<Subscriptions />} />
          <Route path="/budgets" element={<Budgets />} />
          <Route path="/people" element={<People />} />
          <Route path="/investments" element={<Investments />} />
          <Route path="/networth" element={<NetWorth />} />
          <Route path="/tax" element={<Tax />} />
          <Route path="/imports" element={<Imports onImported={review.reload} />} />
          <Route path="/settings" element={<Settings />} />
        </Routes>
      </main>
    </div>
  );
}
