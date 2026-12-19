// Trip planner: every change updates the plan without reloading the page, and
// museums are added by clicking a suggestion or by typing.
//
// The server does all the work. A change sends the form as usual (fetch instead
// of a page load), and the parts marked data-refresh are swapped for the ones in
// the response. The date, search and filter inputs sit outside those parts, so
// they keep their focus.
//
// Visit times: the Arrive, Leave and Duration (hours, minutes) fields only show the result. What
// the user asked for is kept in the hidden in_<id> and dur_<id> fields, so a
// visit cut short by closing time gets its full length back on a longer day.
(function () {
  var form = document.getElementById("trip-form");
  var search = document.getElementById("museum-search");
  var country = document.getElementById("filter-country");
  var city = document.getElementById("filter-city");
  var places = JSON.parse(document.getElementById("trip-places").textContent);
  var pending = null;      // the request in flight
  var dateTimer = null;
  var typed = null;        // a time or number field still being typed in
  var typedTimer = null;
  var undo = document.getElementById("trip-undo");
  var beforeRemove = "";   // the plan as it was before the last removal

  function planParams(action) {
    var params = new URLSearchParams(new FormData(form));
    // A suggested day isn't a choice: leave it out, so the suggestion stays free.
    form.querySelectorAll("input[data-auto]").forEach(function (input) {
      if (input.type === "hidden" || input.checked) params.delete(input.name);
    });
    // A travel time that was filled in (the default, or a looked-up walk) isn't
    // the user's choice until it is edited. After that any value is, 5 included.
    form.querySelectorAll("input[data-auto-travel]").forEach(function (input) {
      if (input.value === input.defaultValue) params.delete(input.name);
    });
    params.set("action", action);
    return params;
  }

  // `params`: send this plan instead of what the form holds (used by Undo).
  function send(action, params) {
    clearTimeout(dateTimer);
    commitTyped();
    // Undo goes back to the whole plan, so any later change withdraws it.
    undo.hidden = true;
    var removed = "";
    if (action.indexOf("remove:") === 0) {
      var card = document.querySelector('.trip-museum[data-mid="' + action.split(":")[1] + '"]');
      removed = card.querySelector("h4").textContent;
      beforeRemove = planParams("update").toString();
    }
    // The form still holds every change not yet shown, so a newer request
    // replaces an older one without losing anything. An add or remove still in
    // flight is the exception, so further input waits for it (see busy()).
    if (pending) pending.controller.abort();
    var request = { controller: new AbortController(), action: action };
    pending = request;
    var results = document.getElementById("trip-results");
    results.classList.add("trip-updating");

    fetch(form.getAttribute("action") + "?" + (params || planParams(action)), { signal: request.controller.signal })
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
          if (removed) {
            undo.querySelector("span").textContent = "Removed " + removed + ".";
            undo.hidden = false;
          }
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
    // A museum may move to another day: remember where the used control was.
    var focusedTop = focused ? document.activeElement.getBoundingClientRect().top : 0;
    var open = Array.from(document.querySelectorAll("details[open]"), function (d) { return d.id; });
    var settings = Array.from(document.querySelectorAll('[data-settings][aria-expanded="true"]'),
                              function (b) { return b.id; });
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
    settings.forEach(function (id) {
      var button = document.getElementById(id);
      if (button) toggleSettings(button);
    });
    filterSuggestions();
    row = document.querySelector(".suggestion-row");
    if (row) row.scrollLeft = scroll;
    if (focused && focused !== search.id) {
      var element = document.getElementById(focused);
      if (element) {
        element.focus({ preventScroll: true });
        // Hidden elements have no boxes: then there is nothing to follow.
        if (element.getClientRects().length) {
          window.scrollBy(0, element.getBoundingClientRect().top - focusedTop);
        }
      }
    }
  }

  // The day's "Based on" and "Pace", folded away on narrow screens (style.css).
  function toggleSettings(button) {
    var open = button.getAttribute("aria-expanded") !== "true";
    button.setAttribute("aria-expanded", open ? "true" : "false");
    button.closest(".trip-day").classList.toggle("settings-open", open);
  }

  undo.querySelector("button").addEventListener("click", function () {
    if (!busy()) send("update", new URLSearchParams(beforeRemove));
  });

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

  // The duration is shown as hours and minutes, but kept and sent in minutes.
  function durationOf(mid) {
    return Number(field("durh", mid).value) * 60 + Number(field("durm", mid).value);
  }

  function showDuration(mid, minutes) {
    field("durh", mid).value = Math.floor(minutes / 60);
    field("durm", mid).value = minutes % 60;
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
      if (durationOf(mid) > 0) field("set-dur", mid).value = Math.round(durationOf(mid));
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
    return Boolean(element.dataset.time) || element.hasAttribute("data-travel") ||
           element.hasAttribute("data-break") || element.id === "try-start";
  }

  // Changing the order, a travel time or a break changes times, not days.
  function keepAllDays() {
    document.querySelectorAll(".trip-museum").forEach(keepDay);
  }

  // Two visits of one day trading places: the one moving up takes over the
  // earlier arrival, and the one moving down gets its time worked out again.
  function swapArrivals(action) {
    var parts = action.split(":");
    var cards = Array.from(document.querySelectorAll(".trip-museum"));
    var here = cards.findIndex(function (card) { return card.dataset.mid === parts[1]; });
    var there = parts[0] === "up" ? here - 1 : here + 1;
    if (here < 0 || !cards[there]) return;
    var upper = cards[Math.min(here, there)];
    var lower = cards[Math.max(here, there)];
    var first = upper.dataset.mid;
    var second = lower.dataset.mid;
    // Different days, or a visit without times (closed): nothing to hand over.
    if (upper.dataset.day !== lower.dataset.day || !field("in", first) || !field("in", second)) return;

    var startsDay = !cards.slice(0, cards.indexOf(upper)).some(function (card) {
      return card.dataset.day === upper.dataset.day && field("in", card.dataset.mid);
    });
    // Later in the day, a suggested time already follows from the visit before,
    // so only a time the user set is handed over.
    var set = field("set-in", first).value;
    field("set-in", second).value = set || (startsDay ? field("in", first).value : "");
    field("set-in", first).value = "";
  }

  form.addEventListener("input", function (e) {
    if (e.target.hasAttribute("data-travel") || e.target.hasAttribute("data-break")) keepAllDays();
    // A half-typed time reads as empty: wait for the whole of it.
    if (e.target.hasAttribute("data-break") && e.target.type !== "text" && !e.target.value) {
      clearTimeout(typedTimer);
      return;
    }
    if (isTyped(e.target)) waitFor(e.target, 1200);
  });
  form.addEventListener("focusout", function (e) {
    if (typed !== e.target) return;
    // Going from the hours to the minutes is still typing the same duration.
    var next = e.relatedTarget;
    var sameDuration = e.target.dataset.time === "dur" && next && next.dataset.time === "dur" &&
                       next.parentNode === e.target.parentNode;
    if (!sameDuration) waitFor(e.target, 200);
  });
  form.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && isTyped(e.target)) {
      e.preventDefault();
      typed = e.target;
      sendTyped();
    }
  });

  // Back to "what the level above says": the ↺ radio (value ""), or an empty
  // hidden field where a visit has no controls.
  function unset(input) {
    if (input.type !== "radio") input.value = "";
    else if (input.value === "") input.checked = true;
  }

  // A "Based on" or "Pace" setting replaces the narrower ones below it, and any
  // typed length: the last thing changed is what counts.
  function applyLevel(control) {
    var kind = control.dataset.kind;
    var level = control.dataset.level;
    var cards = Array.from(document.querySelectorAll(".trip-museum"));
    if (level === "trip") {
      form.querySelectorAll('[name^="d' + kind + '_"]').forEach(unset);
    } else if (level === "day") {
      var day = control.name.split("_")[1];
      cards = cards.filter(function (card) { return card.dataset.day === day; });
    } else {
      cards = [control.closest(".trip-museum")];
    }
    cards.forEach(function (card) {
      var mid = card.dataset.mid;
      if (level !== "museum") {
        card.querySelectorAll('[name="' + kind + "_" + mid + '"]').forEach(unset);
      }
      field("set-dur", mid).value = "";
    });
  }

  form.addEventListener("click", function (e) {
    var button = e.target.closest('button[type="button"]');
    if (button && button.hasAttribute("data-settings")) { toggleSettings(button); return; }
    if (!button || busy()) return;
    var mid;
    if (button.dataset.step) {
      mid = button.closest("[data-mid]").dataset.mid;
      showDuration(mid, Math.min(720, Math.max(10, durationOf(mid) + Number(button.dataset.step))));
      waitFor(field("durm", mid), 500);   // several clicks, one update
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

  // Add, remove and move buttons.
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var action = e.submitter && e.submitter.name === "action" ? e.submitter.value : "update";
    if (busy()) return;
    if (/^(up|down):/.test(action)) {
      commitTyped();
      keepAllDays();
      swapArrivals(action);
    } else if (/^((un)?break|order|move):/.test(action)) {
      commitTyped();
      keepAllDays();
    }
    send(action);
  });
  // Stops changes made while an add or remove is loading from cancelling it.
  form.addEventListener("click", function (e) {
    if (busy() && e.target.closest("#trip-museums, #trip-results")) {
      e.preventDefault();
      e.stopPropagation();
    }
  }, true);

  // --- Type-to-filter lists --------------------------------------------------

  // "Resistência" matches "resistencia".
  function fold(text) {
    return text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase().trim();
  }

  // A text field with a list under it, used by the museum search and both
  // filters. matchesFor(text) gives the {value, label} rows for what is typed
  // (null: no list); a row without a value is only a message.
  function combobox(input, matchesFor, pick) {
    var list = document.getElementById(input.getAttribute("aria-controls"));
    var active = 0;

    function close() {
      list.hidden = true;
      input.setAttribute("aria-expanded", "false");
    }

    function highlight(index) {
      var items = list.querySelectorAll("li[data-value]");
      if (!items.length) return;
      active = (index + items.length) % items.length;
      items.forEach(function (item, i) {
        item.setAttribute("aria-selected", i === active ? "true" : "false");
      });
      items[active].scrollIntoView({ block: "nearest" });
    }

    function show() {
      var rows = matchesFor(input.value);
      list.textContent = "";
      if (!rows) { close(); return; }
      var selected = 0;
      rows.forEach(function (row, i) {
        var item = document.createElement("li");
        item.setAttribute("role", "option");
        if (row.value !== undefined) item.dataset.value = row.value;
        item.textContent = row.label;
        list.appendChild(item);
        if (row.value === input.value) selected = i;
      });
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      highlight(selected);
    }

    function choose(item) {
      if (!item || item.dataset.value === undefined) return;
      close();
      pick(item.dataset.value);
    }

    input.addEventListener("input", show);
    // Selected, so that typing replaces what is there.
    input.addEventListener("focus", function () { input.select(); show(); });
    input.addEventListener("click", function () { if (list.hidden) show(); });
    input.addEventListener("blur", close);
    input.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (list.hidden) show();
        else highlight(active + (e.key === "ArrowDown" ? 1 : -1));
      } else if (e.key === "Enter") {
        e.preventDefault();          // don't submit the form
        if (!list.hidden) choose(list.querySelector('li[aria-selected="true"]'));
      } else if (e.key === "Escape") {
        close();
      }
    });
    // mousedown, not click: it comes before the input loses focus.
    list.addEventListener("mousedown", function (e) {
      e.preventDefault();
      choose(e.target.closest("li"));
    });
  }

  // --- Country and city filters ----------------------------------------------

  function unique(values) {
    return Array.from(new Set(values));
  }

  // What a filter lets through: a name typed in full means only that one
  // ("Porto" is not "Porto Santo"), a part of a name means all containing it.
  function filterFor(text, names) {
    var wanted = fold(text);
    var full = names.some(function (name) { return fold(name) === wanted; });
    return function (name) {
      if (!wanted) return true;
      return full ? fold(name) === wanted : fold(name).includes(wanted);
    };
  }

  var countries = unique(places.map(function (p) { return p[0]; }));

  // The cities of the countries the country filter lets through.
  function citiesOffered() {
    var fits = filterFor(country.value, countries);
    var cities = places.filter(function (p) { return fits(p[0]); }).map(function (p) { return p[1]; });
    return unique(cities).sort(function (a, b) { return a.localeCompare(b); });
  }

  function filterSuggestions() {
    var countryFits = filterFor(country.value, countries);
    var cityFits = filterFor(city.value, citiesOffered());
    var shown = 0;
    document.querySelectorAll(".suggestion").forEach(function (card) {
      var fits = countryFits(card.dataset.country) && cityFits(card.dataset.city);
      card.hidden = !fits;
      if (fits) shown += 1;
    });
    var empty = document.getElementById("no-suggestions");
    if (empty) empty.hidden = shown > 0;
  }

  // The rows of a filter's list: everything when the field is empty or holds a
  // full name (so another one can be picked), otherwise what contains the text.
  function filterRows(text, names, all, none) {
    var wanted = fold(text);
    var full = names.some(function (name) { return fold(name) === wanted; });
    var found = names.filter(function (name) { return full || fold(name).includes(wanted); });
    var rows = found.map(function (name) { return { value: name, label: name }; });
    if (!wanted || full) rows.unshift({ value: "", label: all });
    return rows.length ? rows : [{ label: none }];
  }

  // A city left over from another country would hide every museum.
  function dropForeignCity() {
    var wanted = fold(city.value);
    if (wanted && !citiesOffered().some(function (name) { return fold(name).includes(wanted); })) {
      city.value = "";
    }
    filterSuggestions();
  }

  combobox(country, function (text) {
    return filterRows(text, countries, "All countries", "No country matches that.");
  }, function (value) {
    country.value = value;
    dropForeignCity();
  });
  combobox(city, function (text) {
    return filterRows(text, citiesOffered(), "All cities", "No city matches that.");
  }, function (value) {
    city.value = value;
    filterSuggestions();
  });
  country.addEventListener("input", filterSuggestions);
  country.addEventListener("blur", dropForeignCity);
  city.addEventListener("input", filterSuggestions);

  // --- Adding by typing ------------------------------------------------------

  // Searches the names of every museum not yet in the plan, whatever the filters say.
  combobox(search, function (text) {
    var words = fold(text).split(/\s+/).filter(Boolean);
    if (!words.length) return null;
    var rows = [];
    document.querySelectorAll(".suggestion").forEach(function (card) {
      var name = fold(card.dataset.name + " " + card.dataset.nameEn);
      if (!words.every(function (w) { return name.includes(w); })) return;
      rows.push({
        value: card.value,           // "add:<museum id>"
        label: card.dataset.name + " (" + card.dataset.city + ")"
      });
    });
    return rows.length ? rows : [{ label: "No museum to add matches that." }];
  }, function (action) {
    if (busy()) return;
    search.value = "";
    send(action);
  });

  // Leaving a saved trip with changes that were not saved: the browser asks first.
  // Saving, copying and deleting are the toolbar's own forms, so they don't ask.
  var leaving = false;
  document.getElementById("trip-toolbar-section").addEventListener("submit", function () { leaving = true; });
  window.addEventListener("beforeunload", function (event) {
    var toolbar = document.getElementById("trip-toolbar");
    if (!leaving && toolbar && toolbar.dataset.unsaved) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
})();
