function toggleClosed(checkbox) {
    const namePrefix = checkbox.name.replace('-closed', '');
    const start = document.querySelector(`[name="${namePrefix}-start_time"]`);
    const end = document.querySelector(`[name="${namePrefix}-end_time"]`);
    const last = document.querySelector(`[name="${namePrefix}-last_entry"]`);
    
    if (checkbox.checked) {
        [start, end, last].forEach(el => { 
            if(el) { el.value = ''; el.disabled = true; el.style.opacity = '0.5'; } 
        });
    } else {
        [start, end, last].forEach(el => { 
            if(el) { el.disabled = false; el.style.opacity = '1'; } 
        });
    }
}

function togglePeriod(checkbox) {
    const namePrefix = checkbox.name.replace('-has_period', '');
    const fields = ['month_from', 'day_from', 'month_to', 'day_to'];
    
    if (checkbox.checked) {
        fields.forEach(f => {
            const el = document.querySelector(`[name="${namePrefix}-${f}"]`);
            if(el) { el.disabled = false; el.style.opacity = '1'; }
        });
    } else {
        fields.forEach(f => {
            const el = document.querySelector(`[name="${namePrefix}-${f}"]`);
            if(el) { el.value = ''; el.disabled = true; el.style.opacity = '0.5'; }
        });
    }
}

function setDays(btn, daysStr) {
    const card = btn.closest('.card');
    const checkboxes = card.querySelectorAll('input[name$="-days"]');
    const days = daysStr ? daysStr.split(',') : [];
    checkboxes.forEach(cb => {
        cb.checked = days.includes(cb.value);
    });
}

// Show only the sections that belong to the chosen rule type.
function syncKind(select) {
    const card = select.closest('.card');
    const kind = select.value;
    card.querySelectorAll('.rule-weekly').forEach(el => el.classList.toggle('d-none', kind !== 'weekly'));
    card.querySelectorAll('.rule-date').forEach(el => el.classList.toggle('d-none', kind !== 'date'));
}

function addDate(btn) {
    const container = btn.closest('.rule-date').querySelector('.date-rows');
    const clone = container.querySelector('.date-row').cloneNode(true);
    clone.querySelectorAll('select, input').forEach(el => el.value = '');
    container.appendChild(clone);
}

// Shortcut buttons (1 Jan, 25 Dec...): fill the first empty date row, or add a row.
function addDateShortcut(btn, month, day) {
    const container = btn.closest('.rule-date').querySelector('.date-rows');
    const rows = [...container.querySelectorAll('.date-row')];
    const values = r => [r.querySelector('select').value, r.querySelector('input').value];
    if (rows.some(r => values(r)[0] == month && values(r)[1] == day)) return;   // already there
    let row = rows.find(r => !values(r)[0] && !values(r)[1]);
    if (!row) {
        row = rows[0].cloneNode(true);
        container.appendChild(row);
    }
    row.querySelector('select').value = month;
    row.querySelector('input').value = day;
}

// "+ Add movable holiday" adds an empty dropdown; the Easter Sunday button passes its key.
function addMovable(btn, key) {
    const section = btn.closest('.rule-date');
    const container = section.querySelector('.movable-rows');
    const selects = [...container.querySelectorAll('select')];
    if (key && selects.some(s => s.value === key)) return;   // already there
    let select = key ? selects.find(s => !s.value) : null;  // reuse an empty dropdown
    if (!select) {
        const row = section.querySelector('.movable-row-template').content.firstElementChild.cloneNode(true);
        container.appendChild(row);
        select = row.querySelector('select');
    }
    if (key) select.value = key;
}

function removeDate(btn) {
    const row = btn.closest('.date-row');
    if (btn.closest('.date-rows').querySelectorAll('.date-row').length > 1) {
        row.remove();
    } else {
        row.querySelectorAll('select, input').forEach(el => el.value = '');  // keep one empty row
    }
}

// Initialize states on page load for existing rules
document.addEventListener('DOMContentLoaded', function() {
    document.querySelectorAll('#hours-rules-container select[name$="-kind"]').forEach(s => syncKind(s));
    document.querySelectorAll('input[type="checkbox"][name$="-closed"]').forEach(cb => toggleClosed(cb));
    document.querySelectorAll('input[type="checkbox"][name$="-has_period"]').forEach(cb => togglePeriod(cb));
});

// How many rules the page already has (set on the container in the template).
let ruleIndex = Number(document.getElementById('hours-rules-container').dataset.ruleCount);

function addRule() {
    const template = document.getElementById('blank-rule-template').innerHTML;
    const html = template.replace(/__i__/g, ruleIndex);
    document.getElementById('hours-rules-container').insertAdjacentHTML('beforeend', html);
    ruleIndex++;
    
    // Re-initialize toggles for the new rule
    const newCard = document.getElementById('hours-rules-container').lastElementChild;
    const closedCb = newCard.querySelector('input[name$="-closed"]');
    const periodCb = newCard.querySelector('input[name$="-has_period"]');
    const kindSelect = newCard.querySelector('select[name$="-kind"]');
    if (closedCb) toggleClosed(closedCb);
    if (periodCb) togglePeriod(periodCb);
    if (kindSelect) syncKind(kindSelect);
}

function previewHours() {
    const form = document.getElementById('hours-rules-form');
    const data = new FormData(form);
    data.append('action', 'preview');
    
    fetch(form.dataset.url, {
        method: 'POST',
        body: data
    })
    .then(response => response.json())
    .then(data => {
        document.getElementById('hours-preview-container').innerHTML = data.html;
    });
}

function saveHours() {
    const form = document.getElementById('hours-rules-form');
    const data = new FormData(form);
    data.append('action', 'save');
    
    fetch(form.dataset.url, {
        method: 'POST',
        body: data
    })
    .then(response => response.json())
    .then(data => {
        if (data.saved) {
            location.reload();
        } else {
            document.getElementById('hours-preview-container').innerHTML = data.html;
        }
    });
}
