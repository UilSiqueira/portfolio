// The panel's numbers (admin.py's /api/data): pure functions, no DOM, so `node --test`
// checks them (tests/web/panel.test.mjs). Days are UTC, newest first from the server.

/** Sums the given counters over the days. */
export function total(days, keys) {
  const sums = Object.fromEntries(keys.map((k) => [k, 0]));
  for (const day of days || []) for (const k of keys) sums[k] += Number(day[k] || 0);
  return sums;
}

/** The counters starting with `prefix` (`scenario_`, `ref_`...) summed over the days,
 * largest first, as [name without the prefix, count]. */
export function breakdown(days, prefix) {
  const sums = {};
  for (const day of days || []) {
    for (const [k, v] of Object.entries(day)) {
      if (k.startsWith(prefix)) sums[k.slice(prefix.length)] = (sums[k.slice(prefix.length)] || 0) + Number(v);
    }
  }
  return Object.entries(sums).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

/** One row per day for the table, newest first: the site's requests, the chat's and the
 * agent's numbers. Days with nothing anywhere are left out. */
export function dailyRows(data) {
  const byDay = {};
  const at = (day) => (byDay[day] ||= { day, site: 0, chat: {}, agent: {} });
  for (const v of data.visits || []) at(v.day).site = v.requests;
  for (const d of data.chat || []) at(d.day).chat = d;
  for (const d of data.agent || []) at(d.day).agent = d;
  return Object.values(byDay)
    .filter((r) => r.site || Object.keys(r.chat).length || Object.keys(r.agent).length)
    .sort((a, b) => b.day.localeCompare(a.day));
}

/** The chat's answers past a limit: per visitor, and for everyone. */
export function limited(day) {
  return Number(day.reason_visitor_limit || 0) + Number(day.reason_daily_cap || 0);
}

/** "linkedin.com" from the counter name `linkedin_com` (ops_agent's `_ref`). Hyphens
 * became underscores too, so a host with one reads with a dot there. */
export function refLabel(name) {
  if (name === "direct" || name === "") return "direto / sem origem";
  if (name === "other") return "outro";
  return name.replaceAll("_", ".");
}

export const money = (usd) => `US$ ${Number(usd || 0).toFixed(4)}`;
