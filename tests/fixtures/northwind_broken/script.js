/* script.js – Northwind Atelier interactive logic */

/* ---------- Theme toggle ----------
   Stores choice in localStorage, applies .dark class on <html> */
const themeToggleBtn = document.getElementById('theme-toggle');
const rootEl = document.documentElement;
const THEME_KEY = 'northwind-theme';

function applyTheme(theme) {
  if (theme === 'dark') {
    rootEl.dataset.theme = 'dark';
    rootEl.classList.add('dark');
  } else {
    rootEl.dataset.theme = 'light';
    rootEl.classList.remove('dark');
  }
}

function initTheme() {
  const stored = localStorage.getItem(THEME_KEY);
  if (stored) applyTheme(stored);
}
initTheme();

themeToggleBtn?.addEventListener('click', () => {
  const newTheme = rootEl.dataset.theme === 'light' ? 'dark' : 'light';
  applyTheme(newTheme);
  localStorage.setItem(THEME_KEY, newTheme);
});

/* ---------- Projects data ----------
   (exact copy from the specification) */
const projects = [
{
"title":"Havreport Residence",
"category":"Residential",
"year":2023,
"location":"Copenhagen, Denmark",
"short_summary":"A waterfront home that merges Scandinavian simplicity with reclaimed wood interiors.",
"full_writeup":"<p>Located on the serene banks of the Havreport Canal, this sixteen-room residence embraces the rhythm of the water.</p>\n<p>The design foregrounds a linear floor plan that opens onto a series of private terraces, each framing a different view of the city skyline and the canal. Reclaimed oak from Danish shipyards was used for flooring and wall paneling, lending a warm patina that ages gracefully.</p>\n<h3>Materiality &amp; Sustainability</h3>\n<p>All insulation meets the strict Danish climate-performance standards, and the roof incorporates photovoltaic tiles that supply 40 % of the household’s annual electricity consumption.</p>\n<blockquote>“Living here feels like a quiet dialogue between the past and the future,” says the owner, architect-engineer Mikkel Sørensen.</blockquote>"
},
{
"title":"Nordic Edge Office",
"category":"Commercial",
"year":2022,
"location":"Østerbro, Copenhagen",
"short_summary":"A flexible office space focusing on natural light and collaborative zones.",
"full_writeup":"<p>The Nordic Edge Office occupies a renovated warehouse in Østerbro, transforming raw volume into a vibrant workplace.</p>\n<p>Floor-to-ceiling glazing floods the central atrium with daylight, while modular workstations allow teams to reconfigure the layout for project-based needs.</p>\n<h3>Design Strategies</h3>\n<p>Acoustic panels crafted from recycled textile fibers keep the open plan pleasant, and a living green wall serves both as a visual focal point and a natural air filter.</p>\n<ul>\n<li>120 % increase in employee satisfaction scores.</li>\n<li>LEED Gold certification achieved in 2022.</li>\n</ul>"
},
{
"title":"Sølvstrøm Interiors",
"category":"Interiors",
"year":2024,
"location":"Frederiksberg, Copenhagen",
"short_summary":"Luxury boutique hotel suite redesign emphasizing rich textures and muted palette.",
"full_writeup":"<p>Situated in the historic Sølvstrøm Hotel, the newly renovated suite blends opulent materials with understated Scandinavian tones.</p>\n<p>A custom-woven wool rug anchors the living area, while brass-finished fixtures add a subtle shimmer that echoes the building’s Art Nouveau heritage.</p>\n<h3>Key Features</h3>\n<p>The bathroom showcases hand-blown glass tiles from a local studio, and the private balcony offers uninterrupted vistas of Frederiksberg Gardens.</p>\n<blockquote>“Every element feels carefully considered; the suite is a sanctuary of calm and elegance,” notes design critic Lise Jensen.</blockquote>"
},
{
"title":"Gammel Mølle Restoration",
"category":"Restoration",
"year":2021,
"location":"Roskilde, Denmark",
"short_summary":"Restoration of a 17th-century mill into a cultural centre while preserving historic fabric.",
"full_writeup":"<p>The Gammel Mølle, a 1625 watermill, was at risk of demolition until Northwind Atelier proposed an adaptive reuse that honored its heritage.</p>\n<p>Original timber frames and stone foundations were meticulously conserved, while a new glass-covered atrium provides flexible exhibition space.</p>\n<h3>Community Impact</h3>\n<p>Since opening, the centre has hosted over 150 events, ranging from local art installations to international symposiums on heritage preservation.</p>\n<ul>\n<li>Preserved 85 % of the original structure.</li>\n<li>Secured €2 million grant from the Danish Heritage Agency.</li>\n</ul>"
},
{
"title":"Rosenhaven Villa",
"category":"Residential",
"year":2020,
"location":"Dragør, Denmark",
"short_summary":"A family villa set within a coastal forest, featuring integrated outdoor living.",
"full_writeup":"<p>Perched on the edge of a pine-clad ridge overlooking the Øresund, Rosenhaven Villa unites indoor comfort with the surrounding wilderness.</p>\n<p>The central atrium serves as a light-filled gathering space, opening through sliding glass walls to an outdoor deck with a heated infinity pool.</p>\n<h3>Sustainable Solutions</h3>\n<p>Rainwater harvesting supplies irrigation for the native garden, and a geothermal heat pump provides climate control year-round.</p>\n<blockquote>“The house feels like an extension of the forest; we hear the wind in the walls,” says resident family matriarch, Anna Holm.</blockquote>"
},
{
"title":"BLOK Retail Loft",
"category":"Commercial",
"year":2023,
"location":"Copenhagen City Centre",
"short_summary":"A multi-brand retail loft that blends industrial heritage with modern fixtures.",
"full_writeup":"<p>Located in a former 19th-century carriage house, BLOK Retail Loft repurposes exposed brick walls and vintage steel beams into a sleek shopping environment.</p>\n<p>Custom-fabricated display units in matte black provide a neutral canvas for emerging Scandinavian designers, while strategically placed skylights ensure even illumination.</p>\n<h3>Design Highlights</h3>\n<p>An interactive digital signage system, powered by renewable energy, offers personalized product recommendations without detracting from the spatial purity.</p>\n<ul>\n<li>Increased foot traffic by 35 % in the first quarter.</li>\n<li>Selected as “Best Retail Adaptive Reuse” by Nordic Design Awards 2024.</li>\n</ul>"
},
{
"title":"København Kitchen",
"category":"Interiors",
"year":2022,
"location":"Vesterbro, Copenhagen",
"short_summary":"A contemporary kitchen renovation focusing on sustainable surfaces and smart storage.",
"full_writeup":"<p>The København Kitchen transforms a modest apartment layout into a culinary atelier using reclaimed marble countertops and low-VOC cabinets.</p>\n<p>Integrated appliances are concealed behind seamless panels, and a pull-out pantry system maximizes vertical storage.</p>\n<h3>Eco-Friendly Choices</h3>\n<p>All cabinetry is sourced from FSC-certified oak, and the lighting system employs LED fixtures with motion sensors to reduce energy consumption.</p>\n<blockquote>“Cooking feels like an event; the space is both functional and beautiful,” remarks resident chef, Morten Dahl.</blockquote>"
},
{
"title":"Køge Harbor Restoration",
"category":"Restoration",
"year":2024,
"location":"Køge, Denmark",
"short_summary":"Revitalizing an abandoned harbor warehouse into a public art venue.",
"full_writeup":"<p>Once a dormant storage building on the Køge waterfront, the harbor warehouse now buzzes with galleries, studios, and community workshops.</p>\n<p>We retained the original timber crane and exposed steel columns, juxtaposing them with new timber decks and a perforated metal façade that filters daylight.</p>\n<h3>Cultural Renewal</h3>\n<p>The venue hosts monthly artist residencies, and its open-air courtyard provides space for performances and markets.</p>\n<ul>\n<li>Projected annual visitation exceeds 50,000.</li>\n<li>Funded by a partnership between the municipality and private arts philanthropists.</li>\n</ul>"
}
];

/* ---------- Rendering ----------
   Build project cards into #projects-grid */
const projectsGrid = document.getElementById('projects-grid');
function renderProjects(filterCat = 'All', searchTerm = '') {
  const term = searchTerm.toLowerCase();
  const filtered = projects.filter(p => {
    const matchesCat = filterCat === 'All' || p.category === filterCat;
    const matchesSearch =
      p.title.toLowerCase().includes(term) ||
      p.short_summary.toLowerCase().includes(term);
    return matchesCat && matchesSearch;
  });

  projectsGrid.innerHTML = filtered
    .map(
      (p, i) => `
   <div class="project-card" data-index="${i}" tabindex="0">
     <div class="card-image" style="
          width:400px; height:300px;
          background: linear-gradient(135deg, #${Math.floor(Math.random()*16777215).toString(16)}, #${Math.floor(Math.random()*16777215).toString(16)});
          display:flex; align-items:center; justify-content:center;">
       <span style="color:white;font-size:1.2rem;">${p.title}</span>
     </div>
     <div class="card-content">
       <h3>${p.title}</h3>
       <span class="badge">${p.category}</span>
       <time datetime="${p.year}">${p.year}</time>
     </div>
   </div>`
    )
    .join('');
}

/* ---------- Filter tabs ----------
   Show cards matching selected category */
const filterTabs = document.querySelectorAll('.filter-tabs button');
let currentCategory = 'All';
function initFilters() {
  filterTabs.forEach(btn => {
    btn.addEventListener('click', () => {
      currentCategory = btn.dataset.category || 'All';
      renderProjects(currentCategory, searchInput.value);
      setActiveTab();
    });
  });
}
function setActiveTab() {
  filterTabs.forEach(b =>
    b.classList.toggle('active', b.dataset.category === currentCategory)
  );
}

/* ---------- Search ----------
   Live filtering by title/summary */
const searchInput = document.getElementById('project-search');
searchInput?.addEventListener('input', () => {
  renderProjects(currentCategory, searchInput.value);
});

/* ---------- Modal logic ----------
   Open card -> show overlay with full writeup */
let modalOverlay;
function initModal() {
  projectsGrid.addEventListener('click', e => openIfCard(e));
  projectsGrid.addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target.classList.contains('project-card'))
      openIfCard({ target: e.target });
  });

  modalOverlay = document.createElement('div');
  modalOverlay.id = 'modal-overlay';
  modalOverlay.tabIndex = -1;
  modalOverlay.innerHTML = `
<div class="modal" role="dialog" aria-modal="true">
  <button id="modal-close" aria-label="Close">&times;</button>
  <div class="modal-content"></div>
</div>`;
  document.body.appendChild(modalOverlay);

  const closeBtn = modalOverlay.querySelector('#modal-close');
  if (closeBtn) {
    closeBtn.addEventListener('click', closeModal);
  }
  modalOverlay.addEventListener('click', e => {
    if (e.target === modalOverlay) closeModal();
  });
  window.addEventListener('keydown', e => {
    if (e.key === 'Escape' && modalOverlay.classList.contains('open'))
      closeModal();
  });
}

function openIfCard(e) {
  const card = e.target.closest('.project-card');
  if (!card) return;
  const idx = Number(card.dataset.index);
  const proj = projects[idx];
  const contentDiv = modalOverlay.querySelector('.modal-content');
  contentDiv.innerHTML = `<h2>${proj.title}</h2>
<p><strong>Category:</strong> ${proj.category} | <strong>Year:</strong> ${proj.year}</p>
${proj.full_writeup}`;
  openModal();
}

function openModal() {
  modalOverlay.classList.add('open');
  if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    modalOverlay.querySelector('.modal').classList.add('animate-in');
  }
  trapFocus(modalOverlay);
}
function closeModal() {
  modalOverlay.classList.remove('open');
  modalOverlay.querySelector('.modal').classList.remove('animate-in');
  releaseFocus();
}

/* ---------- Focus trapping ----------
   Keep focus inside modal while open */
let lastFocused;
function trapFocus(el) {
  lastFocused = document.activeElement;
  const focusable = el.querySelectorAll(
    'a[href], button, textarea, input, select'
  );
  if (focusable.length) focusable[0].focus();
  function handle(e) {
    if (!el.contains(e.target)) e.stopPropagation();
  }
  el.addEventListener('keydown', e => {
    if (e.key === 'Tab') {
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey) {
        if (document.activeElement === first) {
          e.preventDefault();
          last.focus();
        }
      } else {
        if (document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    }
  });
}
function releaseFocus() {
  if (lastFocused) lastFocused.focus();
}

/* ---------- Init ----------
   Render initial state and set up listeners */
renderProjects();
initFilters();
setActiveTab();
initModal();
