const works = [
  { id: 'w1', title: 'Harbour Light Studies', category: 'Painting', body: 'A series of twelve oil studies of the harbour at dawn, painted over one winter from the same window, each recording a different weather.' },
  { id: 'w2', title: 'Granite Field Recordings', category: 'Sound', body: 'Forty minutes of quarry ambience recorded across three seasons, layered with the slow rhythm of the stonecutters at work.' },
  { id: 'w3', title: 'Paper Lantern Series', category: 'Sculpture', body: 'Hand-folded lanterns of mulberry paper, lit from within by a single warm source, shown together in a darkened room.' },
  { id: 'w4', title: 'Tidal Charcoal Drawings', category: 'Painting', body: 'Large charcoal drawings made on the beach and partly erased by the incoming tide, then fixed and framed as found.' },
  { id: 'w5', title: 'Birch Bark Assemblage', category: 'Sculpture', body: 'Strips of fallen birch bark pinned in a grid, their curl and colour shifting slowly with the humidity of the room.' },
  { id: 'w6', title: 'Night Ferry Soundscape', category: 'Sound', body: 'An overnight crossing recorded from the lower deck: engines, gulls at first light and the low talk of the night crew.' }
];
const grid = document.getElementById('grid'), tabs = document.querySelector('.filter-tabs'), q = document.getElementById('q');
const dlg = document.getElementById('dlg'), body = document.getElementById('dlg-body');
let cat = 'All';
['All', 'Painting', 'Sound', 'Sculpture'].forEach((c) => {
  const b = document.createElement('button'); b.textContent = c; b.dataset.filter = c;
  b.addEventListener('click', () => { cat = c; render(); }); tabs.appendChild(b);
});
function render() {
  const t = q.value.toLowerCase();
  grid.innerHTML = works.filter((w) => (cat === 'All' || w.category === cat) && w.title.toLowerCase().includes(t))
    .map((w) => `<article class="card" data-id="${w.id}"><h3>${w.title}</h3><p>${w.category}</p></article>`).join('');
}
grid.addEventListener('click', (e) => {
  const c = e.target.closest('.card'); if (!c) return;
  const w = works.find((x) => x.id === c.dataset.id);
  body.innerHTML = `<h2>${w.title}</h2><p>${w.body}</p>`; dlg.hidden = false;
});
document.getElementById('close').addEventListener('click', () => { dlg.hidden = true; });
dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.hidden = true; });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') dlg.hidden = true; });
q.addEventListener('input', render);
document.getElementById('theme-toggle').addEventListener('click', () => {
  const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = t; localStorage.setItem('theme', t);
});
render();
