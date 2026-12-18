  // Runs after the page has loaded: the admin layout loads jQuery and Bootstrap's modal after this point.
  document.addEventListener("DOMContentLoaded", function () {
    var panel = document.getElementById("tickets-panel");
    if (!panel) return;

    var data = JSON.parse(document.getElementById("tickets-data").textContent);
    var modalEl = document.getElementById("ticket-modal");
    document.body.appendChild(modalEl);          // keep the modal out of any positioned parent
    var form = document.getElementById("ticket-form");
    var bulk = document.getElementById("tickets-bulk-form");
    var seasons = document.getElementById("ticket-seasons");
    var seasonTemplate = document.getElementById("ticket-season-template");
    var batchRows = document.getElementById("ticket-batch-rows");
    var batchRowTemplate = document.getElementById("ticket-batch-row-template");
    var ticketRowsInput = form.elements.ticket_rows;
    var preview = document.getElementById("ticket-preview");
    var url = form.dataset.url;
    var mode = "add";
    var nextSeason = 1;

    // Settings shared by every row (form fields) ...
    var PLAIN = ["currency", "notes", "entry_policy", "validity", "validity_value", "validity_unit",
                 "schedule_kind", "weekday", "week_of_month", "month", "day", "start_time", "end_time"];
    // ... the columns of a ticket row (sent as JSON in ticket_rows) ...
    var ROW = ["label", "pass_id", "min_age", "max_age", "resident_country", "resident_municipality", "is_student"];
    // ... and the season period (the price is a row column).
    var SEASON = ["month_from", "day_from", "month_to", "day_to"];

    function setField(name, value) {
      var el = form.elements[name];
      if (!el) return;
      if (el.type === "checkbox") el.checked = !!value;
      else el.value = value == null ? "" : value;
    }

    // Show only the fields that matter for the chosen schedule and validity.
    function sync() {
      var kind = form.elements.schedule_kind.value;
      form.querySelectorAll(".sch-weekday").forEach(function (el) { el.hidden = kind !== "weekday"; });
      form.querySelectorAll(".sch-date").forEach(function (el) { el.hidden = kind !== "date"; });
      form.querySelectorAll(".validity-period").forEach(function (el) { el.hidden = form.elements.validity.value !== "period"; });
    }

    // Open a section when it holds something that isn't the default.
    function openFilledSections() {
      form.querySelectorAll("details[data-fields]").forEach(function (d) {
        var used = d.dataset.fields.split(" ").some(function (name) {
          var el = form.elements[name];
          if (!el) return false;
          if (el.type === "checkbox") return el.checked;
          return el.value !== "" && el.value !== el.options?.[0]?.value;
        });
        d.open = used;
      });
    }

    function addBatchRow(values, afterRow) {
      var fragment = batchRowTemplate.content.cloneNode(true);
      var row = fragment.querySelector("tr");
      Object.keys(values || {}).forEach(function (name) {
        var field = row.querySelector('[data-field="' + name + '"]');
        if (field) {
          if (field.type === "checkbox") field.checked = !!values[name];
          else field.value = values[name] == null ? "" : values[name];
        }
      });
      if (afterRow && afterRow.parentNode === batchRows) afterRow.after(row);
      else batchRows.appendChild(row);
      return row;
    }

    function readBatchRows() {
      return Array.prototype.map.call(batchRows.querySelectorAll("tr"), function (row) {
        var values = {};
        row.querySelectorAll("[data-field]").forEach(function (field) {
          values[field.dataset.field] = field.type === "checkbox" ? field.checked : field.value;
        });
        return values;
      });
    }

    function syncBatchRows() {
      ticketRowsInput.value = JSON.stringify(readBatchRows());
    }

    // add: an empty table that can grow. edit: one pre-filled row (it changes that ticket).
    function openModal(kind, id) {
      mode = kind;
      form.reset();
      seasons.querySelectorAll(".season-row:not(:first-child)").forEach(function (row) { row.remove(); });
      batchRows.innerHTML = "";
      nextSeason = 1;
      preview.innerHTML = "";

      var t = id ? data.tickets[id] : null;
      if (t) {
        PLAIN.forEach(function (name) { setField(name, t[name]); });
        SEASON.forEach(function (name) { setField("seasons-0-" + name, t.season[name]); });
        var values = { price: t.season.price };
        ROW.forEach(function (name) { values[name] = t[name]; });
        addBatchRow(values);
      } else {
        addBatchRow();
      }
      var ids = t ? t.exhibition_ids : data.defaultExhibitions;
      form.querySelectorAll('input[name="exhibition_ids"]').forEach(function (box) {
        box.checked = ids.indexOf(parseInt(box.value, 10)) !== -1;
      });

      var editing = kind === "edit";
      form.elements.ticket_id.value = editing ? id : "";
      document.getElementById("ticket-modal-title").textContent =
        editing ? "Edit ticket" : "Add tickets";
      document.getElementById("ticket-rows-title").textContent = editing ? "Ticket" : "Tickets to create";
      document.getElementById("ticket-delete").hidden = !editing;
      // Editing changes exactly one ticket in one period: no extra rows or periods.
      document.getElementById("ticket-row-add").hidden = editing;
      batchRows.classList.toggle("editing", editing);
      document.getElementById("season-add").hidden = editing;
      syncBatchRows();
      sync();
      openFilledSections();
      $(modalEl).one("shown.bs.modal", function () {
        batchRows.querySelector('[data-field="label"]').focus();
      });
      $(modalEl).modal("show");
    }

    // The server answers JSON; anything else (login page, error page) means the session needs attention.
    function send(body, done) {
      fetch(url, { method: "POST", body: body, credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(done)
        .catch(function () {
          done({ saved: false, html: '<div class="alert alert-danger">The request failed. Reload the page and try again.</div>' });
        });
    }

    function post(formEl, action, extra, box) {
      var body = new FormData(formEl);
      body.append("action", action);
      Object.keys(extra || {}).forEach(function (k) { body.append(k, extra[k]); });
      send(body, function (res) {
        if (res.saved) location.reload();
        else {
          box.innerHTML = res.html;
          // The preview sits at the bottom of the scrollable modal body, below the
          // fold: scroll it into view, otherwise it looks like nothing happened.
          box.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      });
    }

    // --- the modal ---
    document.getElementById("ticket-add").addEventListener("click", function () { openModal("add"); });

    panel.addEventListener("click", function (e) {
      var button = e.target.closest(".ticket-edit");
      if (!button) return;
      e.preventDefault();
      openModal("edit", button.dataset.id);
    });

    form.addEventListener("change", function () { sync(); });
    form.addEventListener("input", function (e) { if (e.target.name === "currency") sync(); });

    form.querySelectorAll("[data-ticket]").forEach(function (button) {
      button.addEventListener("click", function () {
        syncBatchRows();
        post(form, button.dataset.ticket, {}, preview);
      });
    });

    document.getElementById("ticket-row-add").addEventListener("click", function () {
      addBatchRow();
      syncBatchRows();
    });
    batchRows.addEventListener("click", function (e) {
      var row = e.target.closest("tr");
      if (!row) return;
      if (e.target.closest(".ticket-row-duplicate")) {
        var values = {};
        row.querySelectorAll("[data-field]").forEach(function (field) {
          values[field.dataset.field] = field.type === "checkbox" ? field.checked : field.value;
        });
        addBatchRow(values, row);
      } else if (e.target.closest(".ticket-row-remove")) {
        row.remove();
        if (!batchRows.querySelector("tr")) addBatchRow();
      }
      syncBatchRows();
    });
    batchRows.addEventListener("input", syncBatchRows);
    batchRows.addEventListener("change", syncBatchRows);

    document.getElementById("ticket-delete").addEventListener("click", function () {
      if (!confirm("Delete this ticket?")) return;
      var body = new FormData();
      body.append("action", "delete");
      body.append("selected", form.elements.ticket_id.value);
      if (form.elements.csrf_token) body.append("csrf_token", form.elements.csrf_token.value);
      send(body, function (res) {
        if (res.saved) location.reload();
        else {
          preview.innerHTML = res.html;
          preview.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      });
    });

    document.getElementById("season-add").addEventListener("click", function () {
      seasons.insertAdjacentHTML("beforeend", seasonTemplate.innerHTML.replace(/__i__/g, nextSeason++));
      sync();
    });
    seasons.addEventListener("click", function (e) {
      if (e.target.classList.contains("season-remove")) e.target.closest(".season-row").remove();
    });

    var allCurrent = document.getElementById("ex-all");
    if (allCurrent) {
      allCurrent.addEventListener("click", function (e) {
        e.preventDefault();
        form.querySelectorAll('input[name="exhibition_ids"]').forEach(function (b) { b.checked = b.dataset.archived === "0"; });
      });
      document.getElementById("ex-none").addEventListener("click", function (e) {
        e.preventDefault();
        form.querySelectorAll('input[name="exhibition_ids"]').forEach(function (b) { b.checked = false; });
      });
    }

    // --- the table ---
    if (!bulk) return;
    var result = document.getElementById("tickets-bulk-result");

    function selectedBoxes() { return Array.prototype.slice.call(document.querySelectorAll(".ticket-select:checked")); }

    function refreshBulk() {
      var count = selectedBoxes().length;
      document.getElementById("tickets-selected-count").textContent = count;
      bulk.classList.toggle("d-none", count === 0);
      result.innerHTML = "";
    }

    document.getElementById("tickets-table").addEventListener("change", function (e) {
      if (e.target.classList.contains("group-select")) {
        document.querySelectorAll('.ticket-select[data-group="' + e.target.dataset.group + '"]').forEach(function (box) {
          if (!box.closest("tr").hidden) box.checked = e.target.checked;
        });
      }
      refreshBulk();
    });

    // "Change other fields": show the inputs of a group once it is ticked, and only the
    // inputs that matter for the chosen schedule / validity.
    function syncBulkFields() {
      bulk.querySelectorAll(".bulk-group").forEach(function (group) {
        group.querySelector(".bulk-inputs").hidden = !group.querySelector('input[name="bulk_groups"]').checked;
      });
      var labelMode = bulk.elements.set_label_mode.value;
      bulk.querySelectorAll(".bulk-label-find").forEach(function (el) { el.hidden = labelMode !== "replace"; });
      var kind = bulk.elements.set_schedule_kind.value;
      bulk.querySelectorAll(".bulk-sch-weekday").forEach(function (el) { el.hidden = kind !== "weekday"; });
      bulk.querySelectorAll(".bulk-sch-date").forEach(function (el) { el.hidden = kind !== "date"; });
      bulk.querySelectorAll(".bulk-validity-period").forEach(function (el) {
        el.hidden = bulk.elements.set_validity.value !== "period";
      });
    }
    bulk.addEventListener("change", syncBulkFields);
    syncBulkFields();

    bulk.querySelectorAll("[data-bulk]").forEach(function (button) {
      button.addEventListener("click", function () {
        var action = button.dataset.bulk;
        if (action === "delete" && !confirm("Delete " + selectedBoxes().length + " selected ticket(s)?")) return;
        if (action === "bulk_copy" && !confirm("Create a copy of " + selectedBoxes().length + " selected ticket(s)?")) return;
        if (action === "bulk_exhibitions" && bulk.elements.exhibition_mode.value === "replace" &&
            !confirm("Replace the exhibitions of the selected tickets?")) return;
        post(bulk, action, {}, result);
      });
    });

    document.getElementById("tickets-filter").addEventListener("input", function (e) {
      var q = e.target.value.trim().toLowerCase();
      var visible = {};
      document.querySelectorAll(".ticket-row").forEach(function (row) {
        var show = !q || row.dataset.search.indexOf(q) !== -1;
        row.hidden = !show;
        if (show) visible[row.dataset.group] = true;
      });
      document.querySelectorAll(".ticket-group").forEach(function (row) { row.hidden = !visible[row.dataset.group]; });
    });
  });
