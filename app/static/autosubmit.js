// Museum and pass lists: apply the filters as soon as one changes.
(function () {
  var form = document.querySelector("form.pass-filters");
  if (!form) return;
  var timer = null;

  function send() {
    clearTimeout(timer);
    if (form.requestSubmit) form.requestSubmit(); else form.submit();
  }

  form.addEventListener("change", function (event) {
    if (event.target.type === "search") return;   // typing is handled below
    send();
  });
  form.addEventListener("input", function (event) {
    if (event.target.type !== "search") return;
    clearTimeout(timer);
    timer = setTimeout(send, 400);
  });

  // After the page reloads, put the cursor back at the end of the search box.
  var search = form.querySelector("input[type=search]");
  if (search && search.value && sessionStorage.getItem("filter-search-focus") === location.pathname) {
    search.focus();
    search.setSelectionRange(search.value.length, search.value.length);
  }
  form.addEventListener("submit", function () {
    try {
      if (document.activeElement === search) sessionStorage.setItem("filter-search-focus", location.pathname);
      else sessionStorage.removeItem("filter-search-focus");
    } catch (e) {}
  });
})();
