const box = document.getElementById('people');
document.querySelectorAll('[name=seat]').forEach(c => c.addEventListener('change', () => {
  if (!box) return;
  const n = c.value;
  if (!c.checked) { document.getElementById('p' + n)?.remove(); return; }
  box.insertAdjacentHTML('beforeend', `<div id="p${n}">Seat ${n} <input name="name${n}" placeholder="Name" required>
    <input name="age${n}" type="number" min="1" max="120" placeholder="Age" required>
    <select name="gender${n}"><option>Female</option><option>Male</option><option>Other</option></select></div>`);
}));
