/* Laptop remote (/remote, and the "Phone remote" panel on /monitor): sends commands to the phone through /api/remote and shows the phone's state.
   The phone (phone view or installed app) polls for them; see pay.js "remote control". */
(function () {
  const $ = s => document.querySelector(s);
  const KEY = new URLSearchParams(location.search).get("key");
  const q = KEY ? "?key=" + encodeURIComponent(KEY) : "";
  if (KEY && $("#monLink")) $("#monLink").href = "/monitor" + q;     // only on /remote

  async function send(cmd, args) {
    try { await SP.api("POST", "/api/remote/command" + q, { cmd, args: args || {} }); }
    catch (e) { SP.toast(e.message, "error"); }
  }

  const CALLER = { unknown: "unknown number", international: "international number", contact: "saved contact" };
  async function poll() {
    try {
      const s = await SP.api("GET", "/api/remote/state" + q);
      const live = s.age_sec != null && s.age_sec < 8;
      let txt = live ? "Phone connected" : "Waiting for the phone… (open the app on the phone)";
      if (live && s.call && s.call !== "none") txt += ` · on a ${s.call} call, ${Math.floor(s.call_min || 0)} min`;
      if (live && s.screen) txt += ` · screen: ${s.screen}`;
      $("#remStatus").textContent = txt;
      $("#remStatus").classList.toggle("ok", live);
      if (live && s.signals) document.querySelectorAll("#rSignals input").forEach(i => {
        if (document.activeElement !== i) i.checked = !!s.signals[i.dataset.signal];
      });
    } catch (e) { $("#remStatus").textContent = "Not connected to the server: retrying…"; }
    setTimeout(poll, 2000);
  }

  (async function boot() {
    await SP.ready;
    $("#rRing").addEventListener("click", () => { send("ring", { who: $("#rWho").value, kind: $("#rKind").value });
      SP.toast(`Ringing the phone: ${$("#rKind").value} call from an ${CALLER[$("#rWho").value]}`); });
    $("#rEnd").addEventListener("click", () => send("end_call"));
    $("#rReset").addEventListener("click", () => { send("reset"); document.querySelectorAll("#rSignals input").forEach(i => (i.checked = false)); });
    document.querySelectorAll("#rSpeed button").forEach(b => b.addEventListener("click", () => {
      document.querySelectorAll("#rSpeed button").forEach(x => x.setAttribute("aria-pressed", x === b));
      send("speed", { value: Number(b.dataset.val) });
    }));
    document.querySelectorAll("#rSignals input").forEach(i => i.addEventListener("change", () =>
      send("signal", { name: i.dataset.signal, on: i.checked })));
    poll();
  })();
})();
