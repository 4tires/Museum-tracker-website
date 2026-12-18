// How many price rows the page already has (set on the container in the template).
let rowIndex = Number(document.getElementById('prices-rows').dataset.rowCount);

function addRow() {
  const html = document.getElementById('blank-row-template').innerHTML.replace(/__i__/g, rowIndex++);
  document.getElementById('prices-rows').insertAdjacentHTML('beforeend', html);
}

function sendPrices(action) {
  const form = document.getElementById('prices-form');
  const data = new FormData(form);
  data.append('action', action);
  fetch(form.dataset.url, { method: 'POST', body: data })
    .then(r => r.json())
    .then(d => {
      if (d.saved) { location.reload(); }
      else { document.getElementById('prices-preview').innerHTML = d.html; }
    });
}
