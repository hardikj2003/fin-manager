import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { inrShort, monthLabel } from "../format";
import { ChartTooltip, Legend } from "./ui";

const axis = { stroke: "var(--axis)", tick: { fill: "var(--muted)", fontSize: 11.5 }, tickLine: false };

export function CashflowChart({ data, height = 260 }) {
  return (
    <div>
      <Legend items={[{ label: "Income", color: "var(--s1)" }, { label: "Spending", color: "var(--s2)" }]} />
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} margin={{ top: 12, right: 4, left: 4, bottom: 0 }} barGap={2} barCategoryGap="22%">
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis dataKey="month" tickFormatter={(m) => monthLabel(m)} {...axis} />
          <YAxis tickFormatter={inrShort} width={56} {...axis} axisLine={false} />
          <Tooltip content={<ChartTooltip labelFormat={(m) => monthLabel(m, true)} />}
                   cursor={{ fill: "var(--surface-2)" }} />
          <Bar dataKey="income" name="Income" fill="var(--s1)" radius={[4, 4, 0, 0]} maxBarSize={28} />
          <Bar dataKey="spending" name="Spending" fill="var(--s2)" radius={[4, 4, 0, 0]} maxBarSize={28} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function NetWorthChart({ data, height = 280 }) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={data} margin={{ top: 12, right: 8, left: 4, bottom: 0 }}>
        <defs>
          <linearGradient id="nw" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--s1)" stopOpacity={0.25} />
            <stop offset="100%" stopColor="var(--s1)" stopOpacity={0} />
          </linearGradient>
        </defs>
        <CartesianGrid vertical={false} stroke="var(--grid)" />
        <XAxis dataKey="date" tickFormatter={(d) => monthLabel(d.slice(0, 7))} {...axis} />
        <YAxis tickFormatter={inrShort} width={60} {...axis} axisLine={false} />
        <Tooltip content={<ChartTooltip labelFormat={(d) => monthLabel(d.slice(0, 7), true)} />}
                 cursor={{ stroke: "var(--axis)" }} />
        <Area type="monotone" dataKey="net_worth" name="Net worth" stroke="var(--s1)" strokeWidth={2}
              fill="url(#nw)" dot={{ r: 3, fill: "var(--s1)" }} activeDot={{ r: 5 }} />
      </AreaChart>
    </ResponsiveContainer>
  );
}

/** Tiny single-series trend used in tables (one per category = small multiples). */
export function Sparkline({ values, width = 120, height = 28 }) {
  const data = values.map((v, i) => ({ i, v }));
  return (
    <div style={{ width, height }}>
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 3, bottom: 3, left: 2, right: 2 }}>
          <Line type="monotone" dataKey="v" stroke="var(--s1)" strokeWidth={2} dot={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export function SavingsRateChart({ data, height = 200 }) {
  const d = data.map((m) => ({ ...m, rate: m.savings_rate === null ? null : Math.round(m.savings_rate * 100) }));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={d} margin={{ top: 12, right: 8, left: 4, bottom: 0 }}>
        <CartesianGrid vertical={false} stroke="var(--grid)" />
        <XAxis dataKey="month" tickFormatter={(m) => monthLabel(m)} {...axis} />
        <YAxis tickFormatter={(v) => `${v}%`} width={44} {...axis} axisLine={false} />
        <Tooltip content={<ChartTooltip labelFormat={(m) => monthLabel(m, true)} valueFormat={(v) => `${v}%`} />}
                 cursor={{ stroke: "var(--axis)" }} />
        <Line type="monotone" dataKey="rate" name="Savings rate" stroke="var(--s3)" strokeWidth={2}
              dot={{ r: 3, fill: "var(--s3)" }} connectNulls />
      </LineChart>
    </ResponsiveContainer>
  );
}
