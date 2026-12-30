/* Read-only demo UI.
 *
 * Renders the inline snapshot embedded in index.html with zero backend calls.
 * Optionally refreshes from an explicit ?api=<base> endpoint when provided.
 */
(function () {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = n => n == null || !Number.isFinite(Number(n)) ? "—" :
    Number(n).toLocaleString("fa-IR", { maximumFractionDigits: 0 });
  const pct = n => n == null || !Number.isFinite(Number(n)) ? "—" :
    (n > 0 ? "+" : "") + Number(n).toFixed(2) + "٪";
  const cls = n => Number(n) > 0.005 ? "up" : Number(n) < -0.005 ? "down" : "";

  const q = new URLSearchParams(location.search);
  const remoteBase = (q.get("api") || "").replace(/\/$/, "");
  const sc = q.get("sharecode");

  function paint(d) {
    window.__demoData = d;
    $("notice").textContent = d.notice || "";
    $("generated").textContent = "آخرین بروزرسانی: " + (d.generated_at || "—");
    const ph = { premarket: "پیش از بازار", session: "جلسه معاملاتی", closed: "خارج از ساعات بازار" };
    $("phase").textContent = ph[d.schedule?.phase] || " وضعیت نامشخص";

    const bm = d.benchmarks || {};
    const syms = d.symbols || [];
    const top = syms.filter(s => s.last != null).sort((a, b) => String(b.as_of).localeCompare(String(a.as_of))).slice(0, 4);
    $("kpis").innerHTML = [
      { l: "تعداد نمادها", v: fmt(syms.length), s: "دادهٔ لحظه‌ای" },
      { l: "رکوردهای قیمت", v: fmt(d.counts?.quotes), s: "در دیتابیس" },
      { l: "اخبار ذخیره شده", v: fmt(d.counts?.news), s: "از منابع بازار" },
      { l: "تحلیل‌های مدل", v: fmt(d.counts?.impacts), s: "اثر روی نمادها" },
      ...top.map(s => ({ l: s.symbol, v: fmt(s.last), s: "ریال · " + pct(s.change_pct), c: cls(s.change_pct) })),
    ].map(x => '<div class="card"><span class="l">' + esc(x.l) + '</span>' +
      '<span class="v ' + (x.c || "") + '">' + esc(x.v) + '</span>' +
      '<span class="s">' + esc(x.s) + "</span></div>").join("");

    $("benchmarks").innerHTML = Object.entries(bm).map(([k, b]) =>
      '<div class="card"><span class="l">' + esc(b.name || k) + " (" + esc(k) + ')</span>' +
      '<span class="v ' + cls(b.change_pct) + '">' + fmt(b.last) + '</span>' +
      '<span class="s">ریال · ' + pct(b.change_pct) + " · " + esc(b.as_of || "") + "</span></div>"
    ).join("");

    const fcs = d.forecasts || [];
    $("forecast-count").textContent = fcs.length + " تحلیل ذخیره‌شده";
    $("forecasts").innerHTML = fcs.map(f =>
      '<div class="item"><div class="meta"><span class="sym">' + esc(f.symbol) + '</span>' +
      '<span class="fc-exp ' + cls(f.expected_pct) + '">' + pct(f.expected_pct) + '</span>' +
      "<span>افق " + fmt(f.horizon) + " جلسه</span>" +
      "<span>اطمینان: " + esc(f.confidence || "") + "</span>" +
      "<span>" + esc(f.model || "") + "</span>" +
      "<span>" + esc(f.as_of || "") + "</span>" +
      (f.stale ? '<span class="fc-stale">قیمت تغییر کرده</span>' : "") + '</div>' +
      '<div class="fc-narr">' + esc(f.narrative || "") + "</div>" +
      (f.invalidation ? '<div class="fc-inv">باطل‌کننده: ' + esc(f.invalidation) + "</div>" : "") +
      "</div>"
    ).join("") || '<div class="note">هنوز خروجی مدل زبانی وارد نشده است؛ scripts/kaggle_run.py --mode forecast --import را اجرا کن.</div>';

    const filter = ($("q").value || "").trim().toLowerCase();
    const rows = syms.filter(s => !filter ||
      (s.symbol + " " + s.name + " " + (s.sector || "")).toLowerCase().includes(filter));
    $("symbols").innerHTML = rows.map(s =>
      "<tr><td><b>" + esc(s.symbol) + "</b></td><td>" + esc(s.name) + "</td><td>" +
      esc(s.sector || "—") + "</td><td>" + fmt(s.last) + '</td><td class="' + cls(s.change_pct) +
      '">' + pct(s.change_pct) + "</td><td>" + esc(s.as_of || "—") + "</td></tr>"
    ).join("") || '<tr><td colspan="6" class="note">نمادی یافت نشد.</td></tr>';

    const news = d.news || [];
    $("news-count").textContent = news.length + " مورد اخیر";
    $("news").innerHTML = news.map(n =>
      '<div class="item"><div class="meta"><span class="sym">' + esc(n.symbol) + '</span>' +
      '<span class="' + cls(n.direction === "positive" ? 1 : n.direction === "negative" ? -1 : 0) + '">' +
      esc(n.direction === "positive" ? "مثبت" : n.direction === "negative" ? "منفی" : n.direction || "") + "</span>" +
      "<span>اطمینان: " + fmt((Number(n.confidence) || 0) * 100) + "٪</span>" +
      "<span>" + esc(n.model || "") + "</span>" +
      "<span>" + esc(n.posted_at || "") + '</span></div>' +
      '<div class="reason">' + esc(n.reason || n.text || "") + "</div></div>"
    ).join("") || '<div class="note">هنوز تحلیلی ثبت نشده است.</div>';

    const pm = d.schedule?.last_premarket;
    $("counts").textContent = pm
      ? "آخرین پیش‌بازار: " + esc(pm.at || "") + " · تحلیل " + fmt(pm.analyzed) + " خبر"
      : "پایش ساعات بازار تهران فعال است";
  }

  $("q").addEventListener("input", () => {
    if (window.__demoData) paint(window.__demoData);
  });

  // 1. Paint immediately from the embedded snapshot (works on any static host).
  if (window.TSE_SNAPSHOT && window.TSE_SNAPSHOT.ok) {
    paint(window.TSE_SNAPSHOT);
    $("conn").textContent = "اسنپشات استاتیک · " + (window.TSE_SNAPSHOT.generated_at || "");
  } else {
    $("notice").innerHTML = '<span class="err">اسنپشات درون صفحه یافت نشد؛ اسکریپت build_static_demo.py را اجرا کن.</span>';
    $("conn").textContent = "داده وجود ندارد";
  }

  // 2. Optional live refresh only when the caller explicitly provides ?api=
  async function refresh() {
    if (!remoteBase) return;
    try {
      const url = remoteBase + "/api/demo/snapshot" +
        (sc ? "?sharecode=" + encodeURIComponent(sc) : "");
      const r = await fetch(url, { cache: "no-store" });
      if (!r.ok) throw new Error("HTTP " + r.status);
      const d = await r.json();
      paint(d);
      $("conn").textContent = "زنده از: " + remoteBase.replace(/^https?:\/\//, "");
    } catch (e) {
      $("conn").textContent = "اسنپشات استاتیک (اتصال زنده برقرار نشد)";
    }
  }
  if (remoteBase) {
    refresh();
    setInterval(refresh, 60000);
  }
})();
