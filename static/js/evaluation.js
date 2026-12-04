/* Evaluation screen: renders reports/*.json via GET /api/metrics. Read-only.

   Model results: our own tests on FIH26 synthetic data (D5 Lite), average precision shown next to
   random guessing (the share of positive cases). Source: reports/fih26_eval.json. */
(function () {
  const $ = s => document.querySelector(s);
  const missing = (name, file) => `<section class="panel" style="margin-bottom:18px"><h2 class="section">${name}</h2>
    <p class="caveat">Not generated yet (<code>${file}</code>).</p></section>`;

  const LABELS = {
    cv: "Cross-validation",
    later_newly_flagged: "Later period, newly flagged accounts",
    before_flagging_only: "Before flagging only",
    later_sampled: "Later period, estimated from a sample",
  };
  const MODELS = {
    mule: ["Mule model (receiver side)", "Checks the receiving account for signs of a money-mule account."],
    fraud: ["Fraud model (payer side)", "Checks whether a payment looks like one made by a victim of fraud (scam or account takeover)."],
  };

  function model(key, rows, source) {
    const [title, sub] = MODELS[key];
    return `<section class="panel"><h2 class="section">${title}</h2>
      <p class="small muted">${sub}</p>
      ${rows.map(r => `<h3 class="why-h">${SP.esc(LABELS[r.id] || r.id)}</h3>
        <div class="tiles">
          <div class="tile t-key"><div class="t-label">Average precision</div><div class="t-value">${r.average_precision}</div></div>
          <div class="tile"><div class="t-label">Random guessing</div><div class="t-value">${r.random}</div></div>
        </div>`).join("")}
      <p class="caveat">${SP.esc(source)}. Average precision is shown next to random guessing (the share of positive cases).
        Synthetic data shows the approach is feasible; it is not a measure of real-world accuracy.</p>
      <p class="small muted">Source: <code>reports/fih26_eval.json</code>.</p></section>`;
  }

  function scenarios(s) {
    if (s.status) return missing("Demo scenarios", "reports/scenarios.json");
    return `<section class="panel" style="margin-top:18px"><h2 class="section">Demo scenarios — ${s.passed}/${s.total} match the expected decision</h2>
      <div class="table-wrap"><table><thead><tr><th>#</th><th>Scenario</th><th>Expected</th><th>Actual</th><th>Rule</th><th>Receiver check</th></tr></thead><tbody>
      ${s.scenarios.map(r => `<tr><td>${r.id}</td><td>${SP.esc(r.title)}</td><td>${r.expected.join(" / ")}</td>
        <td><span class="badge b-${r.actual}">${r.passed ? "✓" : "✗"} ${r.actual}</span></td>
        <td><code>${r.pre_pause.matrix_row}${r.post_pause ? " → " + r.post_pause.matrix_row : ""}</code></td>
        <td class="small">${r.pre_pause.mule_status === "ok" ? r.pre_pause.mule_band : "not checked"}</td></tr>`).join("")}
      </tbody></table></div><p class="small muted">Source: <code>reports/scenarios.json</code> (${s.generated_at}).</p></section>`;
  }

  (async function boot() {
    await SP.ready;
    try {
      const m = await SP.api("GET", "/api/metrics");
      const r = m.report;
      $("#evalBody").innerHTML =
        (r.status ? missing("Model results", "reports/fih26_eval.json")
          : `<div class="grid-2">${model("mule", r.models.mule, r.source)}${model("fraud", r.models.fraud, r.source)}</div>`)
        + scenarios(m.scenarios);
    } catch (e) { $("#evalBody").innerHTML = `<p class="form-err">${SP.esc(e.message)}</p>`; }
  })();
})();
