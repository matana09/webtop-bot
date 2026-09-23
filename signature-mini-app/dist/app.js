(() => {
  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) {
    tg.ready();
    tg.expand();
    if (typeof tg.disableVerticalSwipes === "function") {
      tg.disableVerticalSwipes();
    }
  }

  const canvas = document.getElementById("signature");
  const ctx = canvas.getContext("2d");
  const submit = document.getElementById("submit");
  const clear = document.getElementById("clear");
  const status = document.getElementById("status");
  const strokes = [];
  let active = null;

  function token() {
    return new URLSearchParams(location.hash.slice(1)).get("token") || "";
  }

  function resize() {
    const box = canvas.getBoundingClientRect();
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.max(1, Math.round(box.width * ratio));
    canvas.height = Math.max(1, Math.round(box.height * ratio));
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    redraw();
  }

  function redraw() {
    const box = canvas.getBoundingClientRect();
    ctx.clearRect(0, 0, box.width, box.height);
    ctx.strokeStyle = "#14213d";
    ctx.lineWidth = 3;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (const stroke of strokes) {
      if (!stroke.length) continue;
      ctx.beginPath();
      ctx.moveTo(stroke[0].x * box.width, stroke[0].y * box.height);
      for (const point of stroke.slice(1)) ctx.lineTo(point.x * box.width, point.y * box.height);
      ctx.stroke();
    }
  }

  function point(event) {
    const box = canvas.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)),
      y: Math.max(0, Math.min(1, (event.clientY - box.top) / box.height)),
    };
  }

  canvas.addEventListener("pointerdown", event => {
    event.preventDefault();
    canvas.setPointerCapture(event.pointerId);
    active = [point(event)];
    strokes.push(active);
    redraw();
  });
  canvas.addEventListener("pointermove", event => {
    if (!active) return;
    event.preventDefault();
    const next = point(event);
    const last = active[active.length - 1];
    if (Math.hypot(next.x - last.x, next.y - last.y) > .002) active.push(next);
    redraw();
    submit.disabled = strokes.reduce((sum, stroke) => sum + stroke.length, 0) < 10;
  });
  const finish = () => { active = null; };
  canvas.addEventListener("pointerup", finish);
  canvas.addEventListener("pointercancel", finish);

  clear.addEventListener("click", () => {
    strokes.length = 0;
    active = null;
    submit.disabled = true;
    status.textContent = "";
    redraw();
  });

  submit.addEventListener("click", async () => {
    submit.disabled = true;
    clear.disabled = true;
    status.className = "status";
    status.textContent = "שולח תצוגה מקדימה ל-Telegram…";
    try {
      const response = await fetch("/api/signature", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: token(), initData: tg ? tg.initData : "", strokes }),
      });
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error(result.error || "השליחה נכשלה");
      status.className = "status success";
      status.textContent = "התצוגה המקדימה נשלחה. אשרו אותה ב-Telegram.";
      setTimeout(() => { if (tg) tg.close(); }, 900);
    } catch (error) {
      status.textContent = error.message || "השליחה נכשלה";
      submit.disabled = false;
      clear.disabled = false;
    }
  });

  if (!token()) {
    status.textContent = "קישור החתימה אינו תקין. פתחו אותו מחדש מתוך Telegram.";
    submit.disabled = true;
  }
  addEventListener("resize", resize);
  resize();
})();
