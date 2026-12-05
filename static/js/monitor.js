/* Live monitor (laptop): polls GET /api/monitor every 2 seconds and redraws when something changed.
   Shows what the server printed in the terminal: time, payer, payee, amount, receiver risk, payment risk,
   action taken, the user's answers and the outcome. In memory on the server (cleared on restart). */
(function () {
  const $ = s => document.querySelector(s);
  const E = s => SP.esc(s == null ? "" : String(s));
  let seq = -1;
  const KEY = new URLSearchParams(location.search).get("key");      // monitor key, when the server needs one
  const FEED = "/api/monitor" + (KEY ? "?key=" + encodeURIComponent(KEY) : "");

  // The app's own badge colours: green / amber / red.
  const CLS = { low: "b-ALLOW", medium: "b-WARN", elevated: "b-WARN", high: "b-HOLD", ALLOW: "b-ALLOW", WARN: "b-WARN", HOLD: "b-HOLD" };
  const badge = (key, text) => `<span class="badge ${CLS[key] || ""}">${E(text)}</span>`;
  const lvl = l => (l ? l.charAt(0).toUpperCase() + l.slice(1) : "Not checked");

  function answers(a) {
    if (!a) return '<span class="muted">—</span>';
    const parts = Object.entries(a).filter(([k]) => k !== "checklist").map(([k, v]) => `${E(k)}: <strong>${E(v)}</strong>`);
    if (a.checklist && a.checklist.length) parts.push(`checklist: <strong>${E(a.checklist.join(", "))}</strong>`);
    return parts.join("<br>");
  }

  function row(p) {
    const r = p.receiver, m = p.payment;
    return `<tr>
      <td>${E(p.time)}<br><span class="small muted">${E(p.client)}</span></td>
      <td>${E(p.payer)}</td>
      <td><strong>${E(p.payee)}</strong><br><span class="small muted">${E(p.payee_masked)}</span></td>
      <td style="white-space:nowrap">${SP.inr(p.amount)}</td>
      <td>${badge(r.level, lvl(r.level))}${r.score != null ? `<br><span class="small muted">score ${r.score.toFixed(4)}</span>` : ""}</td>
      <td>${badge(m.level, lvl(m.level))}<br><span class="small muted">${m.fraud_score != null ? `fraud ${m.fraud_score.toFixed(4)} · ` : ""}rules ${E(m.rule_band)}</span></td>
      <td class="small">${p.device && p.device.signals.length ? `${E(p.device.signals.join("; "))}<br><span class="muted">simulated</span>` : '<span class="muted">none</span>'}</td>
      <td>${badge(p.decision, p.action)}${p.answers_raised ? '<br><span class="small muted">raised by the answers</span>' : ""}${p.low_value_note ? `<br><span class="small muted">${E(p.low_value_note)}</span>` : ""}</td>
      <td class="small">${answers(p.answers)}</td>
      <td>${p.outcome ? E(p.outcome) : '<span class="muted">open</span>'}</td>
    </tr>`;
  }

  function render(d) {
    const head = `<thead><tr><th>Time</th><th>Payer</th><th>Payee</th><th>Amount</th><th>Receiver risk</th>
      <th>Payment risk</th><th>Device signals</th><th>Action taken</th><th>Answers</th><th>Outcome</th></tr></thead>`;
    $("#monTable").innerHTML = head + `<tbody>${d.payments.length ? d.payments.map(row).join("")
      : '<tr><td colspan="10" class="muted">No payments yet. Make a payment on the phone and it appears here.</td></tr>'}</tbody>`;
  }

  async function poll() {
    try {
      const d = await SP.api("GET", FEED);
      if (d.seq !== seq) { seq = d.seq; render(d); }
      $("#monStatus").textContent = `Live · updated ${new Date().toLocaleTimeString()}`;
    } catch (e) {
      $("#monStatus").textContent = "Not connected to the server: retrying…";
    }
    setTimeout(poll, 2000);
  }

  (async function boot() { await SP.ready; poll(); })();
})();
