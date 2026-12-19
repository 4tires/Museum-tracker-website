// Opening-hours tables: mark today's weekday so it can be found at a glance.
// Only the regular weekly rows; closures and special hours are explained in the table itself
// and in the "Open now / Closed now" line at the top of the page.
(function () {
  var today = new Date().toLocaleDateString("en-GB", { weekday: "long" });
  var heads = document.querySelectorAll(".hours-table tbody th[scope=row]");
  Array.prototype.forEach.call(heads, function (th) {
    if (th.firstChild && th.firstChild.textContent.trim() !== today) return;
    var row = th.parentElement;
    for (var i = 0; i < (th.rowSpan || 1) && row; i++, row = row.nextElementSibling) row.classList.add("today");
    var badge = document.createElement("span");
    badge.className = "today-badge";
    badge.textContent = "today";
    th.appendChild(document.createTextNode(" "));
    th.appendChild(badge);
  });
})();
