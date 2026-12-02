// Crosshair + tooltip for the inline price charts.
document.querySelectorAll(".chart svg[data-series]").forEach((svg) => {
  const data = JSON.parse(svg.dataset.series);
  const lo = +svg.dataset.lo, hi = +svg.dataset.hi, P = +svg.dataset.p, W = +svg.dataset.w, H = +svg.dataset.h;
  const names = svg.closest(".tk")?.dataset.ma?.split(",") || ["MA20", "MA60"];
  const xh = svg.querySelector(".xhair"), dot = svg.querySelector(".dot");
  const tip = svg.parentElement.querySelector(".tip");
  const X = (i) => P + (i * (W - P - 8)) / Math.max(data.length - 1, 1);
  const Y = (v) => 8 + ((hi - v) * (H - 30)) / (hi - lo);
  const fmt = (v) => (v == null ? "—" : v.toLocaleString(undefined, { maximumFractionDigits: 2 }));
  function show(evt) {
    const pt = evt.touches ? evt.touches[0] : evt;
    const r = svg.getBoundingClientRect();
    const x = ((pt.clientX - r.left) / r.width) * W;
    const i = Math.max(0, Math.min(data.length - 1, Math.round(((x - P) * (data.length - 1)) / (W - P - 8))));
    const row = data[i];
    xh.setAttribute("x1", X(i)); xh.setAttribute("x2", X(i));
    dot.setAttribute("cx", X(i)); dot.setAttribute("cy", Y(row[1]));
    tip.hidden = false;
    tip.innerHTML = `<b>${row[0]}</b><br>收盤 ${fmt(row[1])}<br>${names[0]} ${fmt(row[2])}　${names[1]} ${fmt(row[3])}`;
    const left = (X(i) / W) * r.width;
    tip.style.left = Math.min(Math.max(left - tip.offsetWidth / 2, 0), r.width - tip.offsetWidth) + "px";
  }
  function hide() { tip.hidden = true; xh.setAttribute("x1", -10); xh.setAttribute("x2", -10); dot.setAttribute("cx", -10); }
  svg.addEventListener("mousemove", show);
  svg.addEventListener("touchmove", show, { passive: true });
  svg.addEventListener("touchstart", show, { passive: true });
  svg.addEventListener("mouseleave", hide);
});
