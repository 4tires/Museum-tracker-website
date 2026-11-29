// Period buttons (opening hours and ticket prices): inside each group of
// buttons, show the selected period's table and hide the others.
// Loaded on every page by base.html; does nothing where there are no buttons.
(function () {
  document.querySelectorAll(".period-tabs").forEach(function (group) {
    var tabs = group.querySelectorAll(".period-tab");
    tabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        tabs.forEach(function (currentTab) {
          var selected = currentTab === tab;
          currentTab.setAttribute("aria-selected", selected ? "true" : "false");
          document.getElementById(currentTab.dataset.target).hidden = !selected;
        });
      });
    });
  });
})();
