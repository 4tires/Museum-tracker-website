// Passes list: "Compare selected" only works with 2 to N passes ticked.
// Without JavaScript the button always works and the compare page explains what is missing.
(function () {
  var form = document.querySelector("form.compare-form");
  if (!form) return;
  var max = parseInt(form.dataset.max, 10) || 4;
  var boxes = Array.prototype.slice.call(form.querySelectorAll("input[name=ids]"));
  var submit = form.querySelector("[data-compare-submit]");
  var status = form.querySelector("[data-compare-status]");

  function update() {
    var n = boxes.filter(function (b) { return b.checked; }).length;
    submit.disabled = n < 2;
    // At the limit, the other boxes wait until one is unticked.
    boxes.forEach(function (b) { b.disabled = !b.checked && n >= max; });
    status.textContent = n === 0 ? "Tick 2 to " + max + " passes to compare them."
      : n === 1 ? "Tick at least one more."
      : n >= max ? n + " selected (the most you can compare)."
      : n + " selected.";
  }

  form.addEventListener("change", update);
  update();
})();
