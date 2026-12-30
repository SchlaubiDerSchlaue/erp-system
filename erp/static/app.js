'use strict';
document.addEventListener('click', (event) => {
  const confirmButton = event.target.closest('[data-confirm]');
  if (confirmButton && !window.confirm(confirmButton.dataset.confirm)) event.preventDefault();
  if (event.target.closest('[data-back]')) window.history.back();
  if (event.target.closest('[data-print]')) window.print();
  const remove = event.target.closest('.remove-line');
  if (remove && document.querySelectorAll('.line-item').length > 1) { remove.closest('.line-item').remove(); estimate(); }
});
const lineItems = document.querySelector('#line-items');
function estimate() {
  if (!lineItems) return;
  let cents = 0;
  lineItems.querySelectorAll('.line-item').forEach(row => {
    cents += Math.round(Number(row.querySelector('[name=quantity]').value) * Number(row.querySelector('[name=price]').value) * 100);
  });
  document.querySelector('#net-estimate').textContent = (cents/100).toLocaleString('de-DE',{style:'currency',currency:'EUR'});
}
function updatePrice(select) {
  const option = select.selectedOptions[0];
  const purchase = document.querySelector('#document-form').dataset.kind === 'purchase';
  select.closest('.line-item').querySelector('[name=price]').value = (purchase ? option.dataset.cost : option.dataset.price) || '0';
  estimate();
}
if (lineItems) {
  lineItems.addEventListener('input', estimate);
  lineItems.addEventListener('change', e => { if (e.target.name === 'product_id') updatePrice(e.target); });
  document.querySelector('#add-line').addEventListener('click', () => {
    const clone = lineItems.firstElementChild.cloneNode(true);
    clone.querySelector('select').selectedIndex = 0;
    clone.querySelector('[name=quantity]').value = '1';
    clone.querySelector('[name=price]').value = '';
    lineItems.appendChild(clone);
  });
}
const contractLines = document.querySelector('#contract-lines');
if (contractLines) {
  contractLines.addEventListener('change', event => {
    if (!event.target.matches('.contract-product')) return;
    const option = event.target.selectedOptions[0];
    const row = event.target.closest('.contract-line');
    const purchase = document.querySelector('#contract-form').dataset.direction === 'purchase';
    row.querySelector('[name=price]').value = (purchase ? option.dataset.cost : option.dataset.price) || '';
    row.querySelector('[name=kost1]').value = option.dataset.kost1 || '';
    row.querySelector('[name=kost2]').value = option.dataset.kost2 || '';
  });
  contractLines.addEventListener('click', event => {
    if (event.target.matches('.remove-contract-line') && contractLines.children.length>1) event.target.closest('.contract-line').remove();
    if (event.target.matches('.remove-price-period')) event.target.closest('.price-period').remove();
    if (event.target.matches('.add-price-period')) {
      const row = event.target.closest('.contract-line');
      const fragment = row.querySelector('.price-period-template').content.cloneNode(true);
      const key = row.querySelector('[name=line_key]').value;
      fragment.querySelectorAll('[data-price-prefix]').forEach(input => input.name=input.dataset.pricePrefix+key);
      row.querySelector('.price-periods').appendChild(fragment);
    }
  });
  document.querySelector('#add-contract-line').addEventListener('click', () => {
    const row = contractLines.firstElementChild.cloneNode(true);
    row.querySelector('select').selectedIndex=0;
    row.querySelectorAll('input').forEach(input => input.value=input.name==='quantity'?'1':'');
    const key = window.crypto.randomUUID();
    row.querySelector('[name=line_key]').value=key;
    const marker = row.querySelector('[data-schedule-marker]');
    marker.name='schedule_present_'+key;
    marker.value='1';
    row.querySelector('.price-periods').replaceChildren();
    contractLines.appendChild(row);
  });
}
const accountRules = document.querySelector('#account-rules');
if (accountRules) {
  document.querySelector('#add-account-rule').addEventListener('click', () => {
    accountRules.appendChild(document.querySelector('#account-rule-template').content.cloneNode(true));
  });
  accountRules.addEventListener('click', event => {
    if (event.target.matches('.remove-account-rule')) event.target.closest('.account-rule').remove();
  });
}
document.querySelectorAll('input[type=file]').forEach(input => input.addEventListener('change', () => {
  input.setCustomValidity(input.files[0]?.size>10*1024*1024?'Ein Anhang darf höchstens 10 MiB groß sein.':'');
  input.reportValidity();
}));
