// Trip planner: every change updates the plan without reloading the page, and
// museums are added by clicking a suggestion or by typing.
//
// The server does all the work. A change sends the form as usual (fetch instead
// of a page load), and the parts marked data-refresh are swapped for the ones in
// the response. The date, search and filter inputs sit outside those parts, so
// they keep their focus.
//
// Visit times: the Arrive, Leave and Minutes fields only show the result. What
// the user asked for is kept in the hidden in_<id> and dur_<id> fields, so a
// visit cut short by closing time gets its full length back on a longer day.
(function () {
  var form = document.getElementById("trip-form");
  var search = document.getElementById("museum-search");
  var matches = document.getElementById("museum-matches");
  var country = document.getElementById("filter-country");
  var city = document.getElementById("filter-city");
  var pending = null;      // the request in flight
  var dateTimer = null;
  var typed = null;        // a time or number field still being typed in
  var typedTimer = null;
  var active = 0;          // highlighted match

  function planParams(action) {
    var params = new URLSearchParams(new FormData(form));
    // A suggested day isn't a choice: leave it out, so the suggestion stays free.
    form.querySelectorAll("input[data-auto]").forEach(function (input) {
      if (input.type === "hidden" || input.checked) params.delete(input.name);
    });
    params.set("action", action);
    return params;
  }

  function send(action) {
    clearTimeout(dateTimer);
    commitTyped();
    // The form still holds every change not yet shown, so a newer request
    // replaces an older one without losing anything. An add or remove still in
    // flight is the exception, so further input waits for it (see busy()).
    if (pending) pending.controller.abort();
    var request = { controller: new AbortController(), action: action };
    pending = request;
    var results = document.getElementById("trip-results");
    results.classList.add("trip-updating");

    fetch(form.getAttribute("action") + "?" + planParams(action), { signal: request.controller.signal })
      .then(function (response) {
        return response.text().then(function (html) {
          var page = new DOMParser().parseFromString(html, "text/html");
          // Logged out, or an error page: let the browser show it.
          if (!response.ok || !page.getElementById("trip-form")) {
            window.location.assign(response.url);
            return;
          }
          swap(page);
          history.replaceState(null, "", response.url);
          pending = null;
        });
      })
      .catch(function (error) {
        if (error.name === "AbortError") return;
        pending = null;
        results.classList.remove("trip-updating");
        window.alert("The plan couldn't be updated. Check your connection and try again.");
      });
  }

  function busy() {
    return pending !== null && pending.action !== "update";
  }

  function swap(page) {
    var focused = document.activeElement ? document.activeElement.id : "";
    var open = Array.from(document.querySelectorAll("details[open]"), function (d) { return d.id; });
    var row = document.querySelector(".suggestion-row");
    var scroll = row ? row.scrollLeft : 0;

    // The server may have corrected the other date (last day before the first).
    document.querySelectorAll("#trip-from, #trip-to").forEach(function (input) {
      if (input !== document.activeElement) input.value = page.getElementById(input.id).value;
    });

    document.querySelectorAll("[data-refresh]").forEach(function (part) {
      part.replaceWith(page.getElementById(part.id));
    });

    open.forEach(function (id) {
      var details = document.getElementById(id);
      if (details) details.open = true;
    });
    filterSuggestions();
    row = document.querySelector(".suggestion-row");
    if (row) row.scrollLeft = scroll;
    if (focused && focused !== search.id) {
      var element = document.getElementById(focused);
      if (element) element.focus({ preventScroll: true });
    }
  }

  // --- Changes -------------------------------------------------------------

  function sendDate(input) {
    if (busy()) { dateTimer = setTimeout(sendDate, 200, input); return; }
    if (!input.value || input.value >= "1900") send("update");
  }

  // --- Visit times and lengths ----------------------------------------------

  function field(name, mid) {
    return document.getElementById(name + "-" + mid);
  }

  function minutesOf(clock) {
    var parts = clock.split(":");
    return Number(parts[0]) * 60 + Number(parts[1]);
  }

  // A museum whose times were set by hand stays on its day.
  function keepDay(card) {
    card.querySelectorAll('input[name^="day_"][data-auto]').forEach(function (input) {
      input.removeAttribute("data-auto");
    });
  }

  // Move what was typed into the hidden fields that are sent.
  function commitTyped() {
    clearTimeout(typedTimer);
    var input = typed;
    typed = null;
    if (!input || !input.dataset.time || !input.value) return;
    var card = input.closest("[data-mid]");
    var mid = card.dataset.mid;
    keepDay(card);
    var arrive = field("in", mid).value;
    if (input.dataset.time === "in") {
      field("set-in", mid).value = input.value;
    } else if (input.dataset.time === "dur") {
      if (Number(input.value) > 0) field("set-dur", mid).value = Math.round(Number(input.value));
    } else if (arrive && minutesOf(input.value) > minutesOf(arrive)) {
      // Leave: keeps the arrival where it is and changes the length.
      field("set-in", mid).value = arrive;
      field("set-dur", mid).value = minutesOf(input.value) - minutesOf(arrive);
    }
  }

  function sendTyped() {
    clearTimeout(typedTimer);
    if (!typed) return;
    if (busy()) { typedTimer = setTimeout(sendTyped, 200); return; }
    send("update");            // commits first
  }

  // Wait until the typing stops: a time is entered one part at a time.
  function waitFor(input, delay) {
    if (typed && typed !== input) commitTyped();
    clearTimeout(typedTimer);
    typed = input;
    typedTimer = setTimeout(sendTyped, delay);
  }

  function isTyped(element) {
    return Boolean(element.dataset.time) || element.id === "try-start";
  }

  form.addEventListener("input", function (e) {
    if (isTyped(e.target)) waitFor(e.target, 1200);
  });
  form.addEventListener("focusout", function (e) {
    if (typed === e.target) waitFor(e.target, 200);
  });
  form.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && isTyped(e.target)) {
      e.preventDefault();
      typed = e.target;
      sendTyped();
    }
  });

  // A "Based on" or "Pace" setting replaces the narrower ones below it, and any
  // typed length: the last thing changed is what counts.
  function applyLevel(select) {
    var kind = select.dataset.kind;
    var level = select.dataset.level;
    var cards = Array.from(document.querySelectorAll(".trip-museum"));
    if (level === "trip") {
      form.querySelectorAll('[data-level="day"][data-kind="' + kind + '"]').forEach(function (s) { s.value = ""; });
      form.querySelectorAll('input[type="hidden"][name^="d' + kind + '_"]').forEach(function (i) { i.value = ""; });
    } else if (level === "day") {
      var day = select.name.split("_")[1];
      cards = cards.filter(function (card) { return card.dataset.day === day; });
    } else {
      cards = [select.closest(".trip-museum")];
    }
    cards.forEach(function (card) {
      var mid = card.dataset.mid;
      if (level !== "museum") {
        card.querySelectorAll('[name="' + kind + "_" + mid + '"]').forEach(function (s) { s.value = ""; });
      }
      field("set-dur", mid).value = "";
    });
  }

  form.addEventListener("click", function (e) {
    var button = e.target.closest('button[type="button"]');
    if (!button || busy()) return;
    var mid;
    if (button.dataset.step) {
      mid = button.closest("[data-mid]").dataset.mid;
      var input = field("dur", mid);
      input.value = Math.min(720, Math.max(10, Number(input.value) + Number(button.dataset.step)));
      waitFor(input, 500);              // several clicks, one update
    } else if (button.dataset.reset) {
      mid = button.dataset.reset;
      typed = null;
      field("set-in", mid).value = "";
      field("set-dur", mid).value = "";
      button.closest("[data-mid]").querySelectorAll("select").forEach(function (s) { s.value = ""; });
      send("update");
    } else if (button.hasAttribute("data-best-start")) {
      typed = null;
      document.getElementById("try-start").disabled = true;     // not sent
      send("update");
    }
  });

  // --- Other changes ----------------------------------------------------------

  form.addEventListener("change", function (e) {
    if (e.target === country || e.target === city || e.target === search) return;
    if (isTyped(e.target)) return;                  // handled above
    if (e.target.dataset.level) applyLevel(e.target);
    // Another pass starts at its own best time.
    if (e.target.name === "try") {
      var start = document.getElementById("try-start");
      if (start) start.disabled = true;
      if (typed && typed.id === "try-start") typed = null;
    }
    if (e.target.type === "date") {
      // Typing a date fires "change" on partial years (0002, 0020...): wait.
      clearTimeout(dateTimer);
      dateTimer = setTimeout(sendDate, 500, e.target);
      return;
    }
    // A new day starts from that day's cheapest ticket, not the one picked for another day.
    if (e.target.name.startsWith("day_")) {
      var mid = e.target.name.slice(4);
      var cheapest = document.getElementById("pick-" + mid + "-cheapest");
      if (cheapest) cheapest.checked = true;
      else form.querySelectorAll('input[name="pick_' + mid + '"]').forEach(function (r) { r.checked = false; });
    }
    send("update");
  });

  // Add and remove buttons.
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var action = e.submitter && e.submitter.name === "action" ? e.submitter.value : "update";
    if (!busy()) send(action);
  });
  // Stops changes made while an add or remove is loading from cancelling it.
  form.addEventListener("click", function (e) {
    if (busy() && e.target.closest("#trip-museums, #trip-results")) {
      e.preventDefault();
      e.stopPropagation();
    }
  }, true);

  // --- Country and city filters ----------------------------------------------

  function filterSuggestions() {
    var shown = 0;
    var cards = document.querySelectorAll(".suggestion");
    cards.forEach(function (card) {
      var fits = (!country.value || card.dataset.country === country.value) &&
                 (!city.value || card.dataset.city === city.value);
      card.hidden = !fits;
      if (fits) shown += 1;
    });
    var empty = document.getElementById("no-suggestions");
    if (empty) empty.hidden = shown > 0;
  }

  country.addEventListener("change", function () {
    // Only offer the chosen country's cities.
    city.querySelectorAll("option[data-country]").forEach(function (option) {
      option.hidden = option.disabled = Boolean(country.value) && option.dataset.country !== country.value;
    });
    if (city.selectedOptions[0].disabled) city.value = "";
    filterSuggestions();
  });
  city.addEventListener("change", filterSuggestions);

  // --- Adding by typing ------------------------------------------------------

  // "Resistência" matches "resistencia".
  function fold(text) {
    return text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase().trim();
  }

  function closeMatches() {
    matches.hidden = true;
    search.setAttribute("aria-expanded", "false");
  }

  function highlight(index) {
    var items = matches.querySelectorAll("li[data-id]");
    if (!items.length) return;
    active = (index + items.length) % items.length;
    items.forEach(function (item, i) {
      item.setAttribute("aria-selected", i === active ? "true" : "false");
    });
    items[active].scrollIntoView({ block: "nearest" });
  }

  // Searches every museum not yet in the plan, whatever the filters say.
  function showMatches() {
    var words = fold(search.value).split(/\s+/).filter(Boolean);
    matches.textContent = "";
    if (!words.length) { closeMatches(); return; }

    document.querySelectorAll(".suggestion").forEach(function (card) {
      var text = fold(card.dataset.name + " " + card.dataset.city);
      if (!words.every(function (w) { return text.includes(w); })) return;
      var item = document.createElement("li");
      item.setAttribute("role", "option");
      item.dataset.id = card.value;      // "add:<museum id>"
      item.textContent = card.dataset.name + " · " + card.dataset.city;
      matches.appendChild(item);
    });
    if (!matches.children.length) {
      var none = document.createElement("li");
      none.textContent = "No museum to add matches that.";
      matches.appendChild(none);
    }
    matches.hidden = false;
    search.setAttribute("aria-expanded", "true");
    highlight(0);
  }

  function addMatch(item) {
    if (!item || !item.dataset.id || busy()) return;
    search.value = "";
    closeMatches();
    send(item.dataset.id);
  }

  search.addEventListener("input", showMatches);
  search.addEventListener("focus", showMatches);
  search.addEventListener("blur", closeMatches);
  search.addEventListener("keydown", function (e) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      highlight(active + (e.key === "ArrowDown" ? 1 : -1));
    } else if (e.key === "Enter") {
      e.preventDefault();          // don't submit the form
      if (!matches.hidden) addMatch(matches.querySelector('li[aria-selected="true"]'));
    } else if (e.key === "Escape") {
      closeMatches();
    }
  });
  // mousedown, not click: it comes before the input loses focus.
  matches.addEventListener("mousedown", function (e) {
    e.preventDefault();
    addMatch(e.target.closest("li"));
  });
})();
