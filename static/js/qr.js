/* QR scanning for UPI payment codes (used by the web app and the phone app).

   SP.qr.parse(text)        -> {vpa, name, amount} or null. Reads the standard UPI format
                               upi://pay?pa=<upi id>&pn=<name>&am=<amount>&cu=INR (a bare UPI ID also works).
   SP.qr.startCamera(video, onText, onError) -> stop()   rear camera, scans a few times a second
   SP.qr.fromFile(file)     -> Promise<text|null>       a photo or screenshot of a QR code

   Decoding uses the browser's built-in BarcodeDetector (Chrome on Android, and other Chromium browsers
   where the platform provides it). Where it is missing, SP.qr.supported is false and the caller offers
   to type the UPI ID instead. The camera needs HTTPS (or localhost). Nothing is uploaded: the image is
   read on the device. */
(function () {
  const VPA_RE = /^[a-zA-Z0-9.\-_]{2,256}@[a-zA-Z][a-zA-Z0-9]{1,63}$/;
  const supported = "BarcodeDetector" in window;
  let detector = null;
  function getDetector() {
    if (!detector && supported) detector = new window.BarcodeDetector({ formats: ["qr_code"] });
    return detector;
  }

  function parse(text) {
    const s = String(text || "").trim();
    if (VPA_RE.test(s)) return { vpa: s.toLowerCase(), name: null, amount: null };
    if (!/^upi:\/\/pay\?/i.test(s)) return null;
    const q = new URLSearchParams(s.slice(s.indexOf("?") + 1));
    const vpa = (q.get("pa") || "").trim().toLowerCase();
    if (!VPA_RE.test(vpa)) return null;
    const am = Number(q.get("am"));
    // The app takes whole rupees only, so the amount is rounded.
    return { vpa, name: q.get("pn") || null, amount: am >= 1 ? Math.round(am) : null };
  }

  async function detect(source) {
    const d = getDetector();
    if (!d) return null;
    const codes = await d.detect(source);
    return codes.length ? codes[0].rawValue : null;
  }

  function startCamera(video, onText, onError) {
    let stream = null, timer = null, stopped = false;
    const stop = () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      if (stream) stream.getTracks().forEach(t => t.stop());
      video.srcObject = null;
    };
    if (!supported) { onError("unsupported"); return stop; }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { onError("no_camera"); return stop; }
    navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false })
      .then(s => {
        if (stopped) { s.getTracks().forEach(t => t.stop()); return; }
        stream = s; video.srcObject = s; video.setAttribute("playsinline", ""); video.muted = true;
        return video.play().then(() => {
          const tick = async () => {
            if (stopped) return;
            try {
              if (video.readyState >= 2) {
                const text = await detect(video);
                if (text && !stopped) { stop(); onText(text); return; }
              }
            } catch (e) { /* try again on the next frame */ }
            timer = setTimeout(tick, 250);
          };
          tick();
        });
      })
      .catch(() => { if (!stopped) onError("no_camera"); });
    return stop;
  }

  async function fromFile(file) {
    if (!supported || !file) return null;
    const bmp = await createImageBitmap(file);
    try { return await detect(bmp); } finally { if (bmp.close) bmp.close(); }
  }

  window.SP = window.SP || {};
  window.SP.qr = { supported, parse, startCamera, fromFile };
})();
