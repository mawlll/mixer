// Nel <head> senza defer: la luce si decide prima del disegno. Senza JavaScript resta buia.
(function () {
  var r = document.documentElement, salvata = null;
  try { salvata = localStorage.getItem("mixer-luce"); } catch (e) { /* memoria chiusa */ }
  r.dataset.luce = salvata === "chiara" ? "chiara" : "buia";
  document.addEventListener("DOMContentLoaded", function () {
    var b = document.querySelector(".luce"), m = document.querySelector(".menu");
    if (b) { b.hidden = false; b.addEventListener("click", function () { r.dataset.luce = r.dataset.luce === "buia" ? "chiara" : "buia"; try { localStorage.setItem("mixer-luce", r.dataset.luce); } catch (e) { /* memoria chiusa */ } }); }
    if (m) {
      document.addEventListener("keydown", function (e) { if (e.key === "Escape" && m.open) { m.open = false; m.querySelector("summary").focus(); } });
      document.addEventListener("click", function (e) { if (m.open && !m.contains(e.target)) m.open = false; });
    }
  });
})();
