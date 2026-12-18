/* ═══════════════════════════════════════════════════════════════
   OBSERVATORIO DE INVESTIGACIÓN · UNAL BOGOTÁ
   app.js — Lógica principal
═══════════════════════════════════════════════════════════════ */

// ─── ESTADO GLOBAL ───────────────────────────────────────────
let allProjects    = [];
let allCategories  = {};
let filters = { search: '' };
let viewMode       = 'grid'; // 'grid' | 'table' | 'charts'
let apiAvailable   = false;
let importGruFile  = null;
let importProductsFile = null;
let currentUser = null;

// ─── PALETA DE COLORES POR MACROCATEGORÍA ────────────────────
const CAT_COLORS = {
  'M00': '#66728B', 'M01': '#162A63', 'M02': '#11897D',
  'M03': '#0F8C80', 'M04': '#B1C92E', 'M05': '#334368',
  'M06': '#16776F', 'M07': '#8FA329', 'M08': '#243B78',
  'M09': '#1F9D90', 'M10': '#6E7F22'
};

// ─── ARRANQUE ─────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
  await loadData();
  await loadSession();
  initFilters();
  initEventListeners();
  renderAll();
});

// ─── CARGA DE DATOS ───────────────────────────────────────────
async function fetchCatalogJson(url) {
  const response = await fetch(url, { cache: 'no-cache' });
  if (!response.ok) throw new Error(url + ' · HTTP ' + response.status);
  return response.json();
}

async function loadData() {
  const sourceNotice = document.getElementById('catalogSource');
  apiAvailable = false;
  try {
    try {
      allProjects = await fetchCatalogJson('/api/projects');
      apiAvailable = true;
    } catch {
      allProjects = await fetchCatalogJson('data/dashboard/proyectos_from_db.json');
      const existingIds = new Set(allProjects.map(p => p.id));
      allProjects.push(...getSavedProjects().filter(p => !existingIds.has(p.id)));
    }
    sourceNotice.textContent = apiAvailable ? '' : 'Mostrando la copia local de consulta.';
    sourceNotice.classList.toggle('hidden', apiAvailable);

    if (apiAvailable) {
      try {
        allCategories = await fetchCatalogJson('/api/categories');
        return;
      } catch {
        // El catálogo sigue viniendo de la API aunque falle la carga de categorías.
      }
    }
    allCategories = await fetchCatalogJson('data/dashboard/categorias.json');
  } catch (error) {
    console.error('Error cargando datos:', error);
    showToast('No se pudieron cargar todos los datos del Observatorio.');
  }
}

// ─── INICIALIZACIÓN DE FILTROS ────────────────────────────────
const displayKey = value => String(value ?? '').normalize('NFD')
  .replace(/\p{M}/gu, '').toLocaleLowerCase('es').replace(/[^\p{L}\p{N}]+/gu, ' ').trim();

const formatNumber = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 4 });

const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
})[char]);

function groupsOf(project) {
  return project.grupos ?? (project.grupo_de_investigacion || '').split(/\s*[;|\n]\s*|\s+y\s+(?=grupo\b)/i).filter(Boolean);
}

function categoriesOf(project) {
  return project.categorias_manuales ?? [project];
}

const catalogTypeLabels = ['Convocatoria Interna', 'Convocatoria Externa', 'Regalías', 'Jornada Docente'];

const institutionalModes = ['Convocatoria interna', 'Convocatoria externa', 'Convocatoria conjunta',
  'Jornada docente', 'Registro único de proyectos', 'No determinada'];
const royaltyOptions = ['Sí', 'No', 'No determinada'];

function originalTypesOf(project) {
  const values = (project.institucional?.originales || []).map(row => row.tipo_proyecto || row.tipo).filter(Boolean);
  return values.length ? values : (project.tipos_originales?.length ? project.tipos_originales : ['Sin información']);
}

function catalogTypesOf(project) {
  if (project.institucional) {
    const { modalidad, regalias } = project.institucional;
    const labels = modalidad && modalidad !== 'No determinada' ? [modalidad] : [];
    if (regalias === 'Sí') labels.push('Regalías');
    if (regalias === 'No') labels.push('Sin regalías');
    return labels;
  }
  return catalogTypeLabels.filter(label => project.tipos_catalogo?.includes(label));
}

function modalitiesOf(project) {
  return [project.institucional?.modalidad || 'No determinada'];
}

function subLabel(c) {
  return c.subcategoria_id && `${c.subcategoria_id} · ${c.subcategoria}`;
}

function matchesTheme(project) {
  return categoriesOf(project).some(c =>
    (!filters.macro?.size || filters.macro.has(displayKey(c.macrocategoria))) &&
    (!filters.sub?.size || filters.sub.has(displayKey(subLabel(c)))));
}

const filterControls = new Map();

function syncSubcategories() {
  const sub = filterControls.get('sub');
  if (!sub) return;
  const allowed = new Set();
  for (const project of allProjects) {
    for (const category of categoriesOf(project)) {
      if (!filters.macro.size || filters.macro.has(displayKey(category.macrocategoria))) {
        allowed.add(displayKey(subLabel(category)));
      }
    }
  }
  for (const [key, {box}] of sub.options) {
    const compatible = allowed.has(key);
    box.parentElement.classList.toggle('incompatible', !compatible);
    if (!compatible) {
      filters.sub.delete(key);
      box.checked = false;
    }
  }
  sub.updateLabel();
}

function setupFilterPanel() {
  const layout = document.querySelector('.main-layout');
  const toggle = document.getElementById('toggleFilters');
  const mobile = window.matchMedia('(max-width: 768px)');
  function setOpen(open) {
    layout.classList.toggle('filters-closed', !open);
    toggle.setAttribute('aria-expanded', String(open));
  }
  setOpen(!mobile.matches);
  mobile.addEventListener('change', () => setOpen(!mobile.matches));
  toggle.addEventListener('click', () => setOpen(layout.classList.contains('filters-closed')));
  document.getElementById('clearActive').addEventListener('click', clearFilters);
}

function renderActiveFilters() {
  const list = document.getElementById('activeFilters');
  list.replaceChildren();
  function add(label, text, remove) {
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.textContent = text;
    chip.title = label + ' · ' + text;
    chip.setAttribute('aria-label', 'Quitar ' + label + ' ' + text);
    chip.addEventListener('click', remove);
    list.append(chip);
  }
  if (filters.search) add('búsqueda', filters.search, () => {
    document.getElementById('searchInput').value = filters.search = '';
    renderAll();
  });
  for (const [field,label] of filterFields) {
    if (field === 'royalty') {
      const select = document.querySelector('.royalty-filter select');
      if (select.value) add(label, select.selectedOptions[0].text, () => {
        select.value = '';
        select.dispatchEvent(new Event('change'));
      });
      continue;
    }
    for (const key of filters[field]) {
      const {name,box} = filterControls.get(field).options.get(key);
      add(label, name, () => box.click());
    }
  }
  const count = list.childElementCount;
  document.getElementById('toggleFilters').textContent = 'Filtros (' + count + ')';
  document.getElementById('clearActive').hidden = !count;
}

const filterFields = [
  ['dept', 'Departamento', p => [p.departamento]],
  ['group', 'Grupo de investigación', p => groupsOf(p).length ? groupsOf(p) : ['Sin grupo registrado']],
  ['director', 'Profesor / Director', p => p.directores || []],
  ['mode', 'Modalidad del proyecto', modalitiesOf, institutionalModes],
  ['royalty', 'Regalías', p => [p.institucional?.regalias === 'Sí' ? 'Con regalías identificadas' : 'Sin evidencia de regalías']],
  ['macro', 'Macrocategoría', p => categoriesOf(p).map(c => c.macrocategoria)],
  ['sub', 'Subcategoría', p => categoriesOf(p).map(subLabel)],
  ['year', 'Año de propuesta', p => [p.año_inicio]],
  ['protection', 'Susceptible de protección', p => [p.proteccion_producto]],
  ['estado', 'Estado', p => [p.estado]]
];

function sortedLabels(values) {
  const unique = new Map();
  for (const value of values.filter(Boolean)) {
    const key = displayKey(value);
    if (key && !unique.has(key)) unique.set(key, String(value));
  }
  return [...unique].sort((a, b) => a[1].localeCompare(b[1], 'es', { numeric: true }));
}

function initFilters() {
  renderCatalogFilters();
  resetSelect('f_departamento', 'Seleccionar…');
  resetSelect('f_estado', 'Seleccionar…');
  resetSelect('f_macro', 'Seleccionar…');
  document.getElementById('f_sub').innerHTML = '<option value="">Seleccionar macrocategoría primero…</option>';
  const depts = sortedLabels(allProjects.map(p => p.departamento)).map(([, value]) => value);
  populateSelect('f_departamento', allCategories.departamentos || depts, d => ({ value: d, label: d }));
  populateSelect('f_estado', getProjectStates(), s => ({ value: s, label: s }));
  populateMacroSelect('f_macro', allCategories.macrocategorias || []);
}

function renderCatalogFilters() {
  const panel = document.getElementById('catalogFilters');
  panel.replaceChildren();
  filterControls.clear();
  for (const [field, label, values, fixedOptions] of filterFields) {
    if (field === 'royalty') {
      const labelElement = document.createElement('label');
      labelElement.className = 'filter-group royalty-filter';
      labelElement.innerHTML = '<span class="filter-label">Regalías</span><select class="filter-input"></select>';
      const select = labelElement.querySelector('select');
      for (const text of ['Todos los proyectos', 'Con regalías identificadas', 'Sin evidencia de regalías']) {
        const key = select.length ? displayKey(text) : '';
        const option = new Option(text, key);
        option.selected = Boolean(filters.royalty?.has(key));
        select.add(option);
      }
      select.addEventListener('change', () => {
        filters.royalty = new Set(select.value ? [select.value] : []);
        renderAll();
      });
      panel.append(labelElement);
      continue;
    }
    const available = sortedLabels(fixedOptions ?? allProjects.flatMap(values));
    const counts = new Map();
    if (fixedOptions) {
      for (const project of allProjects) {
        for (const value of new Set(values(project).map(displayKey))) {
          counts.set(value, (counts.get(value) || 0) + 1);
        }
      }
    }
    const selected = new Set([...(filters[field] || [])].filter(key =>
      available.some(([id]) => id === key) && (!fixedOptions || counts.has(key))
    ));
    filters[field] = selected;
    const widget = document.createElement('details');
    widget.className = 'catalog-filter';
    widget.innerHTML = `
      <summary></summary>
      <div class="catalog-filter-controls">
        <input type="search" class="filter-input" placeholder="Buscar opciones" aria-label="Buscar en ${label}">
        <button type="button">Limpiar</button>
      </div>
      <div class="catalog-filter-options"></div>`;
    const summary = widget.querySelector('summary');
    const updateLabel = () => { summary.textContent = selected.size ? `${label} (${selected.size})` : label; };
    const options = widget.querySelector('.catalog-filter-options');
    const controls = new Map();
    filterControls.set(field, {options:controls, updateLabel});
    for (const [key, name] of available) {
      const row = document.createElement('label');
      const box = document.createElement('input');
      box.type = 'checkbox';
      controls.set(key, {box,name});
      box.checked = selected.has(key);
      box.disabled = Boolean(fixedOptions && !counts.has(key));
      box.addEventListener('change', () => {
        if (box.checked) selected.add(key);
        else selected.delete(key);
        if (field === "macro") syncSubcategories();
        updateLabel();
        renderAll();
      });
      row.append(box, document.createTextNode(fixedOptions ? `${name} (${counts.get(key) || 0})` : name));
      options.append(row);
    }
    widget.querySelector('input[type=search]').addEventListener('input', event => {
      for (const row of options.children) row.classList.toggle('hidden', !displayKey(row.textContent).includes(displayKey(event.target.value)));
    });
    widget.querySelector('button').addEventListener('click', () => {
      selected.clear();
      if (field === "macro") syncSubcategories();
      for (const box of options.querySelectorAll('input')) box.checked = false;
      updateLabel();
      renderAll();
    });
    updateLabel();
    panel.append(widget);
  }
  syncSubcategories();
}

function resetSelect(id, placeholder) {
  const sel = document.getElementById(id);
  if (!sel) return;
  sel.innerHTML = `<option value="">${placeholder}</option>`;
}

function getProjectStates() {
  const states = [...new Set(allProjects.map(p => p.estado).filter(Boolean))].sort();
  const configuredStates = allCategories.estados || [];
  configuredStates.forEach(state => {
    if (state && !states.includes(state)) states.push(state);
  });
  return states;
}

function populateSelect(id, items, mapper) {
  const sel = document.getElementById(id);
  if (!sel) return;
  items.forEach(item => {
    const { value, label } = mapper(item);
    const opt = document.createElement('option');
    opt.value = value;
    opt.textContent = label;
    sel.appendChild(opt);
  });
}

function populateMacroSelect(id, macros) {
  const sel = document.getElementById(id);
  if (!sel) return;
  macros.forEach(m => {
    const opt = document.createElement('option');
    opt.value = m.id;
    opt.textContent = `${m.id} — ${m.nombre}`;
    sel.appendChild(opt);
  });
}

// ─── LISTENERS ────────────────────────────────────────────────
function initEventListeners() {
  setupFilterPanel();
  document.getElementById('searchInput').addEventListener('input', e => {
    filters.search = e.target.value.trim();
    renderAll();
  });

  document.getElementById('btnClearFilters').addEventListener('click', clearFilters);
  document.getElementById('btnExportCsv').addEventListener('click', exportFilteredCsv);
  setupFundingTips();
  document.getElementById('fundingMetric').addEventListener('change', () => renderFundingChart(getFiltered()));
  document.getElementById('fundingBreakdown').addEventListener('change', () => renderFundingChart(getFiltered()));

  // Vista
  document.getElementById('btnGrid').addEventListener('click', () => setView('grid'));
  document.getElementById('btnTable').addEventListener('click', () => setView('table'));
  document.getElementById('btnCharts').addEventListener('click', () => setView('charts'));

  // Modal detalle
  document.getElementById('closeDetail').addEventListener('click', closeDetailModal);
  document.getElementById('detailModal').addEventListener('click', e => {
    if (e.target === e.currentTarget) closeDetailModal();
  });

  // Modal agregar
  document.getElementById('closeAdd').addEventListener('click', closeAddModal);
  document.getElementById('cancelAdd').addEventListener('click', closeAddModal);
  document.getElementById('addModal').addEventListener('click', e => {
    if (e.target === e.currentTarget) closeAddModal();
  });

  // Macrocategoría en formulario → actualizar subcategorías
  document.getElementById('f_macro').addEventListener('change', e => {
    updateFormSubcats(e.target.value);
  });

  // Formulario submit
  document.getElementById('addProjectForm').addEventListener('submit', handleAddProject);

  // Importación Excel
  document.getElementById('btnOpenImport').addEventListener('click', openImportModal);
  document.getElementById('closeImport').addEventListener('click', closeImportModal);
  document.getElementById('cancelImport').addEventListener('click', closeImportModal);
  document.getElementById('btnResetImport').addEventListener('click', resetImportModal);
  document.getElementById('btnPreviewImport').addEventListener('click', previewExcelImport);
  document.getElementById('btnConfirmImport').addEventListener('click', confirmExcelImport);
  document.getElementById('importGruFile').addEventListener('change', e => handleImportFileChange(e, 'gru'));
  document.getElementById('importProductsFile').addEventListener('change', e => handleImportFileChange(e, 'products'));
  document.getElementById('importModal').addEventListener('click', e => {
    if (e.target === e.currentTarget) closeImportModal();
  });

  // Acceso opcional de administrador; el dashboard siempre es público.
  document.getElementById('btnReviews').addEventListener('click', () => openReviews());
  document.getElementById('btnLogin').addEventListener('click', openLoginModal);
  document.getElementById('btnLogout').addEventListener('click', logout);
  document.getElementById('closeLogin').addEventListener('click', closeLoginModal);
  document.getElementById('cancelLogin').addEventListener('click', closeLoginModal);
  document.getElementById('loginForm').addEventListener('submit', handleLogin);
  document.getElementById('loginModal').addEventListener('click', e => {
    if (e.target === e.currentTarget) closeLoginModal();
  });

  // Teclado ESC
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      closeDetailModal();
      closeAddModal();
      closeImportModal();
      closeLoginModal();
    }
  });
}

// ─── SESIÓN Y ROLES ──────────────────────────────────────────
async function loadSession() {
  if (!apiAvailable) {
    updateSessionUI();
    return;
  }
  try {
    const response = await fetch('/api/auth/me');
    const data = response.ok ? await response.json() : {};
    currentUser = data.user || null;
  } catch (error) {
    console.warn('No se pudo consultar la sesión:', error);
    currentUser = null;
  }
  updateSessionUI();
}

function updateSessionUI() {
  const isAdmin = currentUser?.role === 'admin';
  document.getElementById('btnReviews').classList.toggle('hidden', !isAdmin);
  document.getElementById('btnOpenImport').classList.toggle('hidden', !isAdmin);
  document.getElementById('btnLogin').classList.toggle('hidden', Boolean(currentUser));
  document.getElementById('btnLogout').classList.toggle('hidden', !currentUser);
  const label = document.getElementById('sessionLabel');
  label.classList.toggle('hidden', !currentUser);
  label.textContent = currentUser ? `${currentUser.username} · Administrador` : '';
}

function openLoginModal() {
  if (!apiAvailable) {
    showToast('El inicio de sesión requiere ejecutar el backend FastAPI.');
    return;
  }
  document.getElementById('loginForm').reset();
  document.getElementById('loginError').classList.add('hidden');
  document.getElementById('loginModal').classList.remove('hidden');
  document.body.style.overflow = 'hidden';
  document.getElementById('loginUsername').focus();
}

function closeLoginModal() {
  document.getElementById('loginModal').classList.add('hidden');
  document.body.style.overflow = '';
}

async function handleLogin(event) {
  event.preventDefault();
  const errorBox = document.getElementById('loginError');
  errorBox.classList.add('hidden');
  const response = await fetch('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      username: document.getElementById('loginUsername').value,
      password: document.getElementById('loginPassword').value,
    }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    errorBox.textContent = data.detail || 'No fue posible iniciar sesión.';
    errorBox.classList.remove('hidden');
    return;
  }
  currentUser = data.user;
  updateSessionUI();
  closeLoginModal();
  await openReviews(true);
}

async function openReviews(automatic = false) {
  const dialog = document.getElementById('executionReviews');
  const filter = document.getElementById('reviewFilter');
  const list = document.getElementById('reviewList');
  const message = document.getElementById('reviewMessage');
  try {
    const reviews = await fetchCatalogJson('/api/execution-reviews');
    if (!currentUser) return;
    const pending = reviews.filter(r => r.estado === 'pendiente').length;
    if (automatic && !pending) return;
    if (!dialog.open) filter.value = 'pendiente';
    document.getElementById('reviewCount').textContent = pending + (pending === 1 ? ' proyecto pendiente' : ' proyectos pendientes');
    const projects = new Map(allProjects.map(p => [p.id, p]));
    function renderReviews() {
      const shown = reviews.filter(r => r.estado === filter.value);
      list.innerHTML = shown.map(row => {
        const p = projects.get(row.id);
        if (!p) return '';
        const f = p.finanzas;
        const funds = ['interna','externa'].filter(key => f[key] != null)
          .map(key => 'Financiación ' + key + ' · ' + showMoney(f[key])).join('  ·  ');
        return `<form class="review-item" data-id="${row.id}">
          <div class="detail-section-label">HERMES ${escapeHtml(p.codigo_hermes || '—')} · Finalización ${row.fecha ? row.fecha.split('-').reverse().join('/') : 'no registrada'}</div>
          <h3>${escapeHtml(p.nombre)}</h3>
          <p>Dirección · ${escapeHtml(p.directores.join(' · ') || 'Sin registrar')}</p>
          <p class="review-funds">${funds || 'Presupuesto no registrado'}</p>
          <label>Valor ejecutado (COP)<input class="form-input" inputmode="decimal" required placeholder="Ej. 1.500.000" value="${row.importe ?? ''}"></label>
          <div class="review-actions">
            <button type="submit" class="btn-submit">Guardar</button>
            ${row.estado === 'pendiente' ? '<button type="submit" formnovalidate class="btn-cancel" data-missing>Revisado sin información</button>' : ''}
          </div></form>`;
      }).join('') || '<p class="money-note">No hay proyectos en esta lista.</p>';
    }
    filter.onchange = () => { message.textContent = ''; renderReviews(); };
    list.onsubmit = async event => {
      event.preventDefault();
      const form = event.target;
      const missing = event.submitter?.hasAttribute('data-missing');
      const body = missing ? {sin_ejecucion_disponible:true} : {importes:{'Valor ejecutado':form.querySelector('input').value}};
      const buttons = form.querySelectorAll('button');
      buttons.forEach(b => b.disabled = true);
      try {
        const update = await patchCatalog('/api/projects/' + form.dataset.id + '/catalog', body);
        allProjects = allProjects.map(p => p.id === update.id ? update : p);
        renderAll();
        await openReviews();
        message.textContent = 'HERMES ' + update.codigo_hermes + ' · Revisión guardada';
      } catch (error) {
        message.textContent = error.message;
        buttons.forEach(b => b.disabled = false);
      }
    };
    renderReviews();
    if (!dialog.open) { message.textContent = ''; dialog.showModal(); }
  } catch { showToast('No se pudo consultar la lista de revisiones.'); }
}

async function logout() {
  try {
    await fetch('/api/auth/logout', { method: 'POST' });
  } finally {
    currentUser = null;
    updateSessionUI();
    showToast('Sesión cerrada.');
  }
}

function updateFormSubcats(macroId) {
  const sel = document.getElementById('f_sub');
  sel.innerHTML = '<option value="">Seleccionar…</option>';
  if (!macroId) return;
  const macro = allCategories.macrocategorias?.find(m => m.id === macroId);
  if (!macro) return;
  macro.subcategorias.forEach(s => {
    const opt = document.createElement('option');
    opt.value = s.id;
    opt.textContent = s.nombre;
    sel.appendChild(opt);
  });
}

// ─── FILTRADO ─────────────────────────────────────────────────
function getFiltered() {
  const query = displayKey(filters.search);
  const matches = allProjects.filter(p => {
    if (query) {
      const haystack = [
        p.codigo_hermes, p.nombre, p.objetivo, p.departamento,
        groupsOf(p), p.directores, p.macrocategoria, p.subcategoria
      ].join(' ').toLowerCase();
      if (!displayKey(haystack).includes(query)) return false;
    }
    if ((filters.macro?.size || filters.sub?.size) && !matchesTheme(p)) return false;
    return filterFields.every(([key, , values]) => {
      if (key === 'macro' || key === 'sub') return true;
      const selected = filters[key];
      return !selected?.size || values(p).some(value => selected.has(displayKey(value)));
    });
  });
  if (!query) return matches;
  const exact = p => displayKey(p.codigo_hermes) === query;
  return matches.filter(exact).concat(matches.filter(p => !exact(p)));
}

// ─── RENDER PRINCIPAL ─────────────────────────────────────────
function renderAll() {
  renderActiveFilters();
  const filtered = getFiltered();
  updateStats(filtered);
  document.getElementById('resultsCount').textContent = filtered.length;

  if (viewMode === 'grid') renderGrid(filtered);
  else if (viewMode === 'table') renderTable(filtered);
  else renderCharts(filtered);

  const empty = document.getElementById('emptyState');
  if (filtered.length === 0) empty.classList.remove('hidden');
  else empty.classList.add('hidden');
}

function updateStats(filtered) {
  const total   = filtered.length;
  const active  = filtered.filter(p => p.estado === 'En ejecución').length;
  const depts   = new Set(filtered.map(p => p.departamento).filter(Boolean)).size;
  const cats    = new Set(filtered.flatMap(p => categoriesOf(p).map(c => c.macrocategoria_id))).size;

  animateNumber('statTotal',  total);
  animateNumber('statActive', active);
  animateNumber('statDepts',  depts);
  animateNumber('statCats',   cats);
}

function exportFilteredCsv() {
  const projects = getFiltered();
  if (!projects.length) {
    showToast('No hay proyectos para exportar.');
    return;
  }

  const headers = [
    'codigo_hermes',
    'nombre',
    'objetivo',
    'productos_propuestos',
    'productos_logrados',
    'productos',
    'susceptible_proteccion',
    'grupo_investigacion',
    'macrocategoria_id',
    'macrocategoria',
    'subcategoria_id',
    'subcategoria',
    'departamento',
    'anio_inicio',
    'anio_fin',
    'estado',
    'financiacion_interna_cop',
    'financiacion_externa_cop',
    'presupuesto_registrado_cop',
    'valor_ejecutado_cop'
  ];

  const rows = projects.map(project => [
    project.codigo_hermes,
    project.nombre,
    project.objetivo,
    joinCsvList(project.productos_propuestos),
    joinCsvList(project.productos_logrados),
    joinCsvList(project.productos_esperados),
    project.proteccion_producto,
    project.grupo_de_investigacion,
    project.macrocategoria_id,
    project.macrocategoria,
    project.subcategoria_id,
    project.subcategoria,
    project.departamento,
    project.año_inicio,
    project.año_fin,
    project.estado,
    ...financialCsvValues(project)
  ]);

  const csv = [headers, ...rows]
    .map(row => row.map(escapeCsvValue).join(','))
    .join('\n');
  const blob = new Blob([`\uFEFF${csv}`], { type: 'text/csv;charset=utf-8;' });
  const link = document.createElement('a');
  const date = new Date().toISOString().slice(0, 10);

  link.href = URL.createObjectURL(blob);
  link.download = `proyectos_filtrados_${date}.csv`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(link.href);
  showToast(`CSV descargado con ${projects.length} proyectos.`);
}

function financialCsvValues(project) {
  return ['interna', 'externa', 'total', 'ejecutado'].map(key =>
    appliesToMetric(project, key) ? project.finanzas[key] : null
  );
}

function joinCsvList(values) {
  return (values || []).filter(Boolean).join(' | ');
}

function escapeCsvValue(value) {
  if (value === null || value === undefined) return '';
  const text = String(value).replace(/\r?\n|\r/g, ' ').trim();
  if (/[",\n;]/.test(text)) return `"${text.replace(/"/g, '""')}"`;
  return text;
}

function animateNumber(id, target) {
  const el = document.getElementById(id);
  if (!el) return;
  clearInterval(el.counterTimer);
  const current = parseInt(el.textContent) || 0;
  const diff = target - current;
  if (diff === 0) return;
  const steps = 20;
  let step = 0;
  const interval = el.counterTimer = setInterval(() => {
    step++;
    const progress = step / steps;
    const ease = 1 - Math.pow(1 - progress, 3);
    el.textContent = Math.round(current + diff * ease);
    if (step >= steps) { el.textContent = target; clearInterval(interval); }
  }, 16);
}

// ─── GRID ─────────────────────────────────────────────────────
function renderGrid(projects) {
  const grid = document.getElementById('projectsGrid');
  grid.innerHTML = '';
  grid.classList.remove('hidden');
  document.getElementById('projectsTableWrap').classList.add('hidden');
  document.getElementById('chartsView').classList.add('hidden');

  projects.forEach((p, i) => {
    const color = CAT_COLORS[p.macrocategoria_id] || '#11897D';
    const card  = document.createElement('div');
    card.className = 'project-card';
    card.style.cssText = `--card-accent:${color}; animation-delay:${Math.min(i * 30, 200)}ms`;

    card.innerHTML = `
      <div class="card-top">
        <span class="card-code">HERMES ${escapeHtml(p.codigo_hermes || '—')}</span>
        <span class="card-estado ${estadoClass(p.estado)}">${escapeHtml(p.estado)}</span>
      </div>
      <p class="card-name">${escapeHtml(p.nombre)}</p>
      <p class="card-dept">${escapeHtml(p.departamento)}</p>
      <p class="card-group">${escapeHtml(p.grupo_de_investigacion || 'Sin grupo registrado')}</p>
      <div class="card-tags">
        <span class="card-tag tag-cat">${escapeHtml(p.macrocategoria_id)} · ${escapeHtml(shortCat(p.macrocategoria))}</span>
      </div>
      <div class="card-footer">
        <span class="card-year">${p.año_inicio}${p.año_fin ? ' — ' + p.año_fin : ''}</span>
        <span class="card-arrow">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="5" y1="12" x2="19" y2="12"/><polyline points="12 5 19 12 12 19"/></svg>
        </span>
      </div>
    `;

    card.addEventListener('click', () => openDetailModal(p));
    grid.appendChild(card);
  });
}

// ─── TABLE ────────────────────────────────────────────────────
function renderTable(projects) {
  document.getElementById('projectsGrid').classList.add('hidden');
  document.getElementById('chartsView').classList.add('hidden');
  const wrap = document.getElementById('projectsTableWrap');
  wrap.classList.remove('hidden');

  const tbody = document.getElementById('projectsTableBody');
  tbody.innerHTML = '';

  projects.forEach(p => {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td class="td-code">HERMES ${escapeHtml(p.codigo_hermes || '—')}</td>
      <td class="td-name" title="${escapeHtml(p.nombre)}">${escapeHtml(p.nombre)}</td>
      <td class="td-dept" title="${escapeHtml(p.departamento)}">${escapeHtml(p.departamento)}</td>
      <td class="td-group" title="${escapeHtml(p.grupo_de_investigacion || '—')}">${escapeHtml(p.grupo_de_investigacion || '—')}</td>
      <td class="td-cat" title="${escapeHtml(p.macrocategoria)}">${escapeHtml(p.macrocategoria_id)} · ${escapeHtml(shortCat(p.macrocategoria))}</td>
      <td class="td-protection" title="${escapeHtml(p.proteccion_producto || '—')}">${escapeHtml(p.proteccion_producto || '—')}</td>
      <td>${p.año_inicio}</td>
      <td><span class="card-estado ${estadoClass(p.estado)}">${escapeHtml(p.estado)}</span></td>
    `;
    tr.addEventListener('click', () => openDetailModal(p));
    tbody.appendChild(tr);
  });
}

// ─── CHARTS ───────────────────────────────────────────────────
function renderCharts(projects) {
  document.getElementById('projectsGrid').classList.add('hidden');
  document.getElementById('projectsTableWrap').classList.add('hidden');
  document.getElementById('chartsView').classList.remove('hidden');

  document.getElementById('chartDeptTotal').textContent = `${projects.length} proyectos`;
  renderBarChart('chartDepartments', countBy(projects, p => p.departamento || 'Sin departamento'), {
    limit: 8,
    colorFor: (_, index) => chartColor(index)
  });
  renderBarChart('chartYears', countBy(projects, p => p.año_inicio || 'Sin año'), {
    sort: 'key-desc',
    limit: 12,
    colorFor: (_, index) => chartColor(index + 3)
  });
  for (const [id, values] of [
    ['chartModalities', modalitiesOf],
    ['chartGroups', groupsOf]
  ]) renderBarChart(id, countMany(projects, values), { limit: 12 });
  renderBarChart('chartCategories', countMany(projects, p => categoriesOf(p).map(c => c.macrocategoria)), { limit: 12 });
  renderFundingChart(projects);
  renderPieChart('chartStatus', countBy(projects, p => p.estado || 'Sin estado'), label => statusColor(label));
  renderPieChart('chartProtection', countBy(projects, p => p.proteccion_producto || 'Sin dato'), label => protectionColor(label));
}

function countMany(projects, values) {
  const counts = new Map();
  for (const project of projects) {
    for (const [key, label] of sortedLabels(values(project))) {
      const item = counts.get(key) || { label, count: 0 };
      item.count++;
      counts.set(key, item);
    }
  }
  return Object.fromEntries([...counts.values()].map(({ label, count }) => [label, count]));
}

const financeLabels = {
  total: 'Presupuesto registrado', interna: 'Financiación interna registrada',
  externa: 'Financiación externa registrada', ejecutado: 'Valor ejecutado'
};
const financeNote = 'El presupuesto registrado no implica que los recursos se hayan desembolsado.';
const copFormat = new Intl.NumberFormat('es-CO', {maximumFractionDigits: 8});

function showMoney(amount, currency = 'COP') {
  return amount == null ? 'No disponible' : copFormat.format(amount) + ' ' + escapeHtml(currency);
}

// Suma decimal exacta de los importes que entrega el servidor.
function sumAmounts(values) {
  if (!values.length) return null;
  const scale = Math.max(...values.map(v => v.split('.')[1]?.length || 0));
  let sum = 0n;
  for (const value of values) {
    const [whole, fraction = ''] = value.split('.');
    sum += BigInt(whole + fraction.padEnd(scale, '0'));
  }
  if (!scale) return String(sum);
  const digits = String(sum < 0n ? -sum : sum).padStart(scale + 1, '0');
  return (sum < 0n ? '-' : '') + digits.slice(0, -scale) + '.' + digits.slice(-scale);
}

function appliesToMetric(project, key) {
  return key === 'ejecutado' ? project.finanzas?.finalizado : project.finanzas?.aplica_presupuesto;
}

function fundingStats(projects, key) {
  const eligible = projects.filter(p => appliesToMetric(p, key));
  const values = eligible.map(p => p.finanzas[key]).filter(value => value != null);
  const count = values.length, total = eligible.length;
  return {amount:sumAmounts(values), count, total, missing:total-count,
    percent:total ? Math.round(count*1000/total)/10 : 0};
}

function setupFundingTips() {
  const chart = document.getElementById('chartFunding');
  const tip = document.createElement('div');
  tip.className = 'funding-tip';
  tip.hidden = true;
  tip.setAttribute('aria-hidden', 'true');
  document.body.append(tip);
  let anchor, anchorTop;
  const hide = () => { tip.hidden = true; anchor = null; };
  function show(event) {
    const target = event.target.closest('[data-funding-tip]');
    if (!target) return hide();
    tip.textContent = target.getAttribute('aria-label');
    tip.hidden = false;
    const rect = target.getBoundingClientRect();
    anchor = target;
    anchorTop = rect.top;
    const x = event.clientX || rect.left + rect.width / 2;
    const y = rect.top > tip.offsetHeight + 12 ? rect.top - tip.offsetHeight - 8 : rect.bottom + 8;
    tip.style.left = Math.max(8, Math.min(x - tip.offsetWidth / 2, innerWidth - tip.offsetWidth - 8)) + 'px';
    tip.style.top = Math.max(8, Math.min(y, innerHeight - tip.offsetHeight - 8)) + 'px';
  }
  for (const type of ['pointerover','focusin','click']) chart.addEventListener(type, show);
  chart.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') hide(); });
  chart.addEventListener('focusout', hide);
  document.addEventListener('pointerdown', hide, true);
  document.addEventListener('keydown', e => { if (e.key === 'Escape') hide(); });
  window.addEventListener('scroll', () => {
    if (anchor && anchor.getBoundingClientRect().top !== anchorTop) hide();
  }, true);
  window.addEventListener('resize', hide);
}

function fundingTip(name, key, stats) {
  const lines = [name, financeLabels[key] + ' · ' + showMoney(stats.amount)];
  if (key === 'interna' || key === 'externa') {
    lines.push('Proyectos con esta fuente registrada: ' + stats.count);
  } else {
    const executed = key === 'ejecutado';
    const concept = executed ? 'valor ejecutado' : 'presupuesto';
    lines.push((executed ? 'Proyectos finalizados: ' : 'Proyectos considerados: ') + stats.total,
      'Con ' + concept + ' registrado: ' + stats.count, 'Sin ' + concept + ' registrado: ' + stats.missing);
  }
  return 'data-funding-tip aria-label="' + escapeHtml(lines.join('\n')) + '"';
}

function sourceSummary(unique) {
  const counts = [0,0,0,0];
  for (const {finanzas:f} of unique) {
    if (f?.aplica_presupuesto) counts[Number(f.interna != null) + 2 * Number(f.externa != null)]++;
  }
  const sources = ['interna','externa'].map(key => fundingStats(unique,key));
  const [a,b] = sources.map(s => Number(s.amount));
  const share = a + b > 0 && a >= 0 && b >= 0 ? 100 * a / (a + b) : null;
  const legend = sources.map((s,i) => {
    const percent = share == null ? '' : formatNumber.format(Math.round((i ? 100-share : share)*10)/10) + ' %';
    return `<button type="button" class="series-${i}" ${fundingTip('Selección completa',i?'externa':'interna',s)}>
      <span>${i?'Externa':'Interna'}</span><strong>${percent}</strong></button>`;
  }).join('');
  return `<div class="funding-share">
    ${share == null ? '<small>Sin base para calcular porcentajes</small>' :
      `<div class="funding-ring" aria-hidden="true" style="--share:${share}%"></div>`}
    <div><b>Participación en el presupuesto</b><div class="money-legend">${legend}</div></div>
    <details><summary>Proyectos por fuente</summary>
      Solo interna · ${counts[1]}<br>Solo externa · ${counts[2]}<br>Ambas fuentes · ${counts[3]}<br>Sin presupuesto registrado · ${counts[0]}
    </details></div>`;
}

function fundingAxis(max) {
  const [unit, suffix] = max >= 1e9 ? [1e9,' mil M'] : max >= 1e6 ? [1e6,' M'] : max >= 1e3 ? [1e3,' mil'] : [1,''];
  const formatter = new Intl.NumberFormat('es-CO',{maximumSignificantDigits:3});
  return [0,0.5,1].map(f => `<span>${f ? formatter.format(max*f/unit)+suffix : '0'}</span>`).join('');
}

function renderFundingChart(projects) {

  const unique = [...new Map(projects.map(p => [p.codigo_hermes || p.id, p])).values()];
  const breakdown = document.getElementById('fundingBreakdown').value;
  const metric = document.getElementById('fundingMetric').value;
  const currency = unique[0]?.finanzas?.moneda || 'COP';
  const labels = metric === 'resources' ? ['interna','externa'] : [metric === 'total' ? 'total' : 'ejecutado'];
  const cards = ['total', 'ejecutado'].map(key => {
    const title = financeLabels[key];
    const stats = fundingStats(unique, key);
    return `<div class="money-card"><span>${title}</span>
      <strong>${showMoney(stats.amount, currency)}</strong><small>${stats.count} de ${stats.total} proyectos con ${key === 'ejecutado' ? 'valor ejecutado' : 'presupuesto'} registrado</small></div>`;
  }).join('');
  const buckets = new Map();
  for (const p of unique) {
    if (!appliesToMetric(p, labels[0])) continue;
    const keys = {year:[p.año_inicio], department:[p.departamento], mode:modalitiesOf(p),
                  state:[p.estado], type:originalTypesOf(p), group:groupsOf(p)}[breakdown].filter(Boolean);
    for (const [key, name] of sortedLabels(keys.length ? keys : ['Sin información'])) {
      if (!buckets.has(key)) buckets.set(key, {name, rows:[]});
      buckets.get(key).rows.push(p);
    }
  }
  const data = [...buckets.values()].map(({name,rows}) =>
    ({name, stats:labels.map(label => fundingStats(rows,label))}));
  data.sort((a,b) => breakdown === 'year' ? a.name.localeCompare(b.name, 'es', {numeric:true})
    : Number(b.stats[0].amount) - Number(a.stats[0].amount));
  const max = Math.max(0,...data.flatMap(row => row.stats.map(x=>Math.abs(Number(x.amount)))));
  const bars = data.map(({name,stats}) => `<div class="money-row"><b>${escapeHtml(name)}</b><div>
    ${stats.map((s,i) => `<button type="button" class="money-line series-${i}" ${fundingTip(name,labels[i],s)}>
      <span class="funding-track"><span style="width:${max ? 100*Math.abs(Number(s.amount))/max : 0}%"></span></span>
    </button>`).join('')}</div></div>`).join('');
  const notes = {
    year:'Los montos corresponden a proyectos propuestos en cada año. El desembolso o la ejecución pueden ocurrir en otros años.',
    group:'Los grupos pueden compartir proyectos. Sus montos pueden solaparse. El total cuenta cada proyecto una sola vez.',
    type:'Un proyecto puede pertenecer a varios tipos. Los subtotales pueden solaparse.'
  };
  document.getElementById('fundingCards').innerHTML = cards;
  document.getElementById('chartFunding').innerHTML = `
    ${metric === 'resources' && data.length ? sourceSummary(unique) : ''}
    ${notes[breakdown] ? `<p class="money-note">${notes[breakdown]}</p>` : ''}
    ${max ? `<div class="funding-axis"><b>COP</b><div>${fundingAxis(max)}</div></div>` : ''}
    <div class="money-bars">${bars || 'Sin proyectos en esta selección.'}</div>`;
}

function countBy(items, getter) {
  return items.reduce((acc, item) => {
    const key = String(getter(item));
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});
}

function sortedEntries(counts, options = {}) {
  const entries = Object.entries(counts);
  if (options.sort === 'key-desc') {
    entries.sort((a, b) => String(b[0]).localeCompare(String(a[0])));
  } else {
    entries.sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0])));
  }
  return entries.slice(0, options.limit || entries.length);
}

function renderBarChart(id, counts, options = {}) {
  const el = document.getElementById(id);
  const entries = sortedEntries(counts, options);
  const max = Math.max(...entries.map(([, value]) => value), 1);

  if (!entries.length) {
    el.innerHTML = '<p class="chart-empty">Sin datos para visualizar.</p>';
    return;
  }

  el.innerHTML = entries.map(([label, value], index) => {
    const width = Math.max((value / max) * 100, 2);
    const color = options.colorFor ? options.colorFor(label, index) : chartColor(index);
    return `
      <div class="bar-row">
        <div class="bar-label" title="${escapeHtml(label)}">${escapeHtml(label)}</div>
        <div class="bar-track">
          <div class="bar-fill" style="width:${width}%;background:${color}"></div>
        </div>
        <div class="bar-value">${value}</div>
      </div>
    `;
  }).join('');
}

function renderPieChart(id, counts, colorFor) {
  const el = document.getElementById(id);
  const entries = sortedEntries(counts);
  const total = entries.reduce((sum, [, value]) => sum + value, 0);

  if (!entries.length || total === 0) {
    el.innerHTML = '<p class="chart-empty">Sin datos para visualizar.</p>';
    return;
  }

  let start = 0;
  const segments = entries.map(([label, value], index) => {
    const end = start + (value / total) * 100;
    const color = colorFor ? colorFor(label, index) : chartColor(index);
    const segment = `${color} ${start}% ${end}%`;
    start = end;
    return segment;
  }).join(', ');

  const legend = entries.map(([label, value], index) => {
    const color = colorFor ? colorFor(label, index) : chartColor(index);
    const pct = Math.round((value / total) * 100);
    return `
      <div class="pie-legend-row">
        <span class="legend-dot" style="background:${color}"></span>
        <span class="legend-label" title="${escapeHtml(label)}">${escapeHtml(label)}</span>
        <strong>${value} · ${pct}%</strong>
      </div>
    `;
  }).join('');

  el.innerHTML = `
    <div class="pie-chart" style="background:conic-gradient(${segments})">
      <span>${total}</span>
    </div>
    <div class="pie-legend">${legend}</div>
  `;
}

// ─── MODAL DETALLE ────────────────────────────────────────────
function openDetailModal(p, edit = false) {
  const color  = CAT_COLORS[p.macrocategoria_id] || '#11897D';
  const modal  = document.getElementById('detailModal');
  const content = document.getElementById('detailContent');

  const proposedProducts = p.productos_propuestos || [];
  const achievedProducts = p.productos_logrados || [];
  const proposedHTML = proposedProducts.map(pr => `<li>${escapeHtml(pr)}</li>`).join('');
  const achievedHTML = achievedProducts.map(pr => `<li>${escapeHtml(pr)}</li>`).join('');
  const canEdit = currentUser?.role === 'admin';
  const editing = canEdit && edit;
  const badges = catalogTypesOf(p);


  content.innerHTML = `
    <div class="detail-category-bar">
      <div class="detail-category">
        <span class="detail-cat-badge" style="background:${color}22;color:${color}">
          ${escapeHtml(p.macrocategoria_id)}
        </span>
        <span class="detail-category-name">${escapeHtml(p.macrocategoria)}</span>
      </div>
      ${badges.length ? `<div class="detail-project-types">${badges.map(label =>
        `<span class="detail-project-type">${escapeHtml(label)}</span>`).join('')}</div>` : ''}
    </div>

    <h2 class="detail-title">${escapeHtml(p.nombre)}</h2>
    ${projectTypeLine(p, badges)}

    ${canEdit ? `<button type="button" class="detail-edit-toggle" id="toggleProjectEdit">
      ${editing ? 'Cancelar edición' : 'Editar'}
    </button>` : ''}
    ${editing ? institutionalAudit(p.institucional) + renderClassificationForm(p) : `
    <div class="detail-meta">
      <div class="meta-item">
        <div class="meta-item-label">Código HERMES</div>
        <div class="meta-item-val">${escapeHtml(p.codigo_hermes || '—')}</div>
      </div>
      <div class="meta-item">
        <div class="meta-item-label">Estado</div>
        <div class="meta-item-val">
          <span class="card-estado ${estadoClass(p.estado)}">${escapeHtml(p.estado)}</span>
        </div>
      </div>
      <div class="meta-item">
        <div class="meta-item-label">Departamento / Instituto</div>
        <div class="meta-item-val">${escapeHtml(p.departamento)}</div>
      </div>
      <div class="meta-item">
        <div class="meta-item-label">Grupos de investigación</div>
        <div class="meta-item-val detail-groups">${groupsOf(p).map(name => `<span>${escapeHtml(name)}</span>`).join('') || '—'}</div>
      </div>
      <div class="meta-item">
        <div class="meta-item-label">Profesor / Director</div>
        <div class="meta-item-val">${escapeHtml((p.directores || []).join(' · ') || '—')}</div>
      </div>
      <div class="meta-item">
        <div class="meta-item-label">Año de propuesta</div>
        <div class="meta-item-val">${p.año_inicio || '—'}</div>
      </div>
      <div class="meta-item">
        <div class="meta-item-label">Subcategoría</div>
        <div class="meta-item-val">${escapeHtml(p.subcategoria_id)} · ${escapeHtml(p.subcategoria)}</div>
      </div>
      <div class="meta-item">
        <div class="meta-item-label">Protección del producto</div>
        <div class="meta-item-val">${escapeHtml(p.proteccion_producto || '—')}</div>
      </div>
    </div>

    ${p.objetivo ? `
    <div class="detail-section">
      <div class="detail-section-label">Objetivo General</div>
      <p class="detail-section-text">${escapeHtml(p.objetivo)}</p>
    </div>` : ''}

    ${p.ods_principal ? `
    <div class="detail-section">
      <div class="detail-section-label">ODS Principal</div>
      <p class="detail-section-text">${escapeHtml(p.ods_principal)}</p>
    </div>` : ''}

    <div class="detail-section">
      <div class="detail-section-label">Productos propuestos</div>
      ${proposedHTML ? `<ul class="detail-products-list">${proposedHTML}</ul>` :
        '<p class="detail-section-text">Sin productos propuestos registrados.</p>'}
    </div>

    ${achievedHTML ? `
    <div class="detail-section">
      <div class="detail-section-label">Productos logrados</div>
      <ul class="detail-products-list">${achievedHTML}</ul>
    </div>` : ''}

    ${renderFundingDetail(p)}

    `}
  `;

  const toggle = content.querySelector('#toggleProjectEdit');
  toggle?.addEventListener('click', () => openDetailModal(p, !editing));
  content.parentElement.scrollTop = 0;

  const classificationForm = document.getElementById('classificationForm');
  if (classificationForm) {
    const evidence = document.getElementById('financeEvidence');
    if (evidence) evidence.closest('details').addEventListener('toggle', async () => {
      try {
        const data = await fetchCatalogJson('/api/projects/' + p.id + '/finance');
        const lines = [data.formula.join(' + ')];
        for (const source of data.fuentes) {
          lines.push(source.archivo);
          for (const [label, rows] of Object.entries(source.valores))
            for (const row of rows) lines.push(label + ' · ' + row.original + ' · filas ' + row.filas.join(', '));
          for (const [label, file] of Object.entries(source.conservados))
            lines.push(label + ' · conservado de ' + file);
        }
        for (const h of data.historial) lines.push(h.changed_at + ' · ' + h.actor + ' · ' +
          (h.field === 'revision_ejecucion' ? (JSON.parse(h.payload) ? 'Revisado sin información' : 'Revisión reabierta') : h.field.slice(8) + ' · ' + (JSON.parse(h.payload) ?? 'Restaurado')));
        evidence.textContent = lines.join('\n');
      } catch { evidence.textContent = 'No se pudo consultar el historial.'; }
    }, {once:true});
    document.getElementById('clearProjectCategories').addEventListener('click', () => {
      for (const option of document.getElementById('catalogCategories').options) option.selected = false;
    });
    document.getElementById('cancelProjectEdit').addEventListener('click', () => openDetailModal(p));
    classificationForm.addEventListener('submit', e => handleClassificationSubmit(e, p));
  }

  modal.classList.remove('hidden');
  document.body.style.overflow = 'hidden';
}

function closeDetailModal() {
  document.getElementById('detailModal').classList.add('hidden');
  document.body.style.overflow = '';
}

function renderFundingDetail(project) {
  const data = project.finanzas;
  if (!data?.finalizado && !data?.aplica_presupuesto) return '';
  const row = (title, amount) => `<div><dt>${title}</dt><dd>${showMoney(amount)}</dd></div>`;
  let body = '';
  if (data.finalizado) {
    body = data.ejecutado == null ? '<p class="money-note">Valor ejecutado no registrado</p>'
      : `<div class="money-card money-primary"><span>Valor ejecutado</span><strong>${showMoney(data.ejecutado)}</strong></div>`;
  } else if (data.total == null) {
    body = '<p class="money-note">Presupuesto no registrado</p>';
  } else {
    const rows = ['interna','externa'].filter(k => data[k] != null)
      .map(k => row('Financiación ' + k, data[k]));
    if (rows.length === 2) rows.push(row('Presupuesto registrado', data.total));
    body = `<dl class="money-fields">${rows.join('')}</dl><p class="money-note">${financeNote}</p>`;
  }
  return `<section class="detail-section project-money">
    <div class="detail-section-label">Información financiera</div>${body}</section>`;
}

function editFunding(project) {
  if (!project.finanzas) return '';
  return `<details class="detail-audit"><summary>Revisar y corregir importes</summary>
    <p class="money-note">Escribe el importe en COP. Borra la corrección para recuperar el valor de HERMES.</p>
    ${Object.keys(project.finanzas.campos).map(label => {
      const field = project.finanzas.campos[label];
      const manual = field.origen === 'Manual' ? field.importe : '';
      return `<label>${label}<input class="form-input" data-finance="${label}" value="${manual}"
        placeholder="${field.importe == null ? field.estado : showMoney(field.importe, field.moneda)}"></label>`;
    }).join('')}
    <div id="financeEvidence"></div></details>`;
}

function projectTypeLine(project, badges) {
  const keys = new Set(badges.map(displayKey));
  const types = originalTypesOf(project).filter(type => {
    const key = displayKey(type);
    if (!key || keys.has(key) || key === 'sin informacion' ||
        key === 'proyecto o programa de investigacion' ||
        /^(proyecto )?(convocatoria|jornada docente|registro unico)/.test(key) ||
        (keys.has('regalias') && key.includes('regalias'))) return false;
    keys.add(key);
    return true;
  });
  return types.length ? `<p class="detail-type-line">${escapeHtml(types.join(' · '))}</p>` : '';
}

function institutionalAudit(data) {
  if (!data) return '';
  const fields = { tipo: 'Tipo', tipo_proyecto: 'Tipo de proyecto',
    tipo_de_convocatoria: 'Ámbito', convocatoria: 'Convocatoria', modalidad: 'Modalidad' };
  const rows = Object.entries(fields).map(([key, label]) => {
    const values = [...new Set(data.originales.map(row => row[key]).filter(Boolean))];
    return values.length ? `<dt>${label}</dt><dd>${escapeHtml(values.join(' · '))}</dd>` : '';
  }).join('');
  return `<details class="detail-audit detail-section">
    <summary>Revisar clasificación y datos de HERMES</summary>
    ${['modalidad', 'regalias'].map(key => `<p class="detail-section-text">
      <strong>${key === 'modalidad' ? 'Modalidad' : 'Regalías'} · ${escapeHtml(data[key])}</strong>
      ${data[key + '_manual'] ? `(corrección manual, sugerencia original: ${escapeHtml(data[key + '_automatica'])})` : ''}
      <br>${escapeHtml(data['motivo_' + key])}</p>`).join('')}
    <dl>${rows}</dl>
  </details>`;
}

function institutionalSelect(project, key, label, options) {
  return `<label>${label}<select class="form-input" id="edit-${key}">
    <option value="">Usar regla automática</option>
    ${options.map(text => `<option ${project.institucional?.[key + '_manual'] === text ? 'selected' : ''}>${text}</option>`).join('')}
  </select></label>`;
}

function renderClassificationForm(project) {
  const checked = new Set(categoriesOf(project).map(c => c.subcategoria_id));
  const options = (allCategories.macrocategorias || []).flatMap(macro =>
    macro.subcategorias.filter(sub => sub.id !== 'M00-S00').map(sub => `<option value="${escapeHtml(macro.id + '/' + sub.id)}"
      ${checked.has(sub.id) ? 'selected' : ''}>${escapeHtml(macro.nombre + ' · ' + sub.nombre)}</option>`)
  ).join('');
  return `
    <form class="detail-section catalog-edit" id="classificationForm">
      <div class="detail-section-label">Edición del catálogo</div>
      ${editFunding(project)}
      ${institutionalSelect(project, 'modalidad', 'Modalidad del proyecto', institutionalModes)}
      ${institutionalSelect(project, 'regalias', 'Financiación mediante regalías', royaltyOptions)}
      <label>Grupos de investigación (uno por línea)
        <textarea id="catalogGroups" class="form-input">${escapeHtml(groupsOf(project).join('\n'))}</textarea>
      </label>
      <label>Directores del proyecto (uno por línea)
        <textarea id="catalogDirectors" class="form-input">${escapeHtml((project.directores || []).join('\n'))}</textarea>
      </label>
      <label>Categorías de protección
        <select id="catalogCategories" class="form-input" multiple size="7">${options}</select>
      </label>
      <div class="classification-actions">
        <button type="button" id="clearProjectCategories">Quitar todas las categorías</button>
        <button type="button" id="cancelProjectEdit">Cancelar</button>
        <button type="submit" class="btn-submit">Guardar cambios</button>
        <button type="submit" class="btn-submit" data-validate="true">Validar clasificación</button>
      </div>
    </form>`;
}

async function patchCatalog(url, body) {
  const response = await fetch(url, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail || 'No se pudo guardar.');
  return result;
}

async function handleClassificationSubmit(event, project) {
  event.preventDefault();
  const submit = event.currentTarget.querySelector('[type=submit]');
  submit.disabled = true;
  try {
    const groups = document.getElementById('catalogGroups').value.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    const categories = [...document.getElementById('catalogCategories').selectedOptions].map(option => {
      const [macrocategoria_id, subcategoria_id] = option.value.split('/');
      return { macrocategoria_id, subcategoria_id };
    });
    const categoryIds = categories.map(item => item.subcategoria_id).sort();
    const before = categoriesOf(project).map(item => item.subcategoria_id)
      .filter(id => id && id !== 'M00-S00').sort();
    const edit = {};
    for (const input of event.currentTarget.querySelectorAll('[data-finance]')) {
      if (input.value.trim() !== input.defaultValue) {
        edit.importes ??= {};
        edit.importes[input.dataset.finance] = input.value.trim() || null;
      }
    }
    for (const key of ['modalidad', 'regalias']) {
      const value = document.getElementById('edit-' + key).value;
      if (value !== (project.institucional?.[key + '_manual'] || '')) edit[key] = value;
    }
    const directors = document.getElementById('catalogDirectors').value.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    if (JSON.stringify(directors) !== JSON.stringify(project.directores || [])) edit.directores = directors;
    if (JSON.stringify(groups) !== JSON.stringify(groupsOf(project))) edit.grupos = groups;
    if (JSON.stringify(categoryIds) !== JSON.stringify(before) || project.clasificacion_origen !== 'manual' && event.submitter?.dataset.validate) {
      edit.categorias = categories;
    }
    const updated = await patchCatalog(`/api/projects/${project.id}/catalog`, edit);
    allProjects = allProjects.map(p => p.id === updated.id ? updated : p);
    renderCatalogFilters();
    renderAll();
    openDetailModal(updated);
    showToast('Cambios guardados.');
  } catch (error) {
    showToast(error.message);
  } finally {
    submit.disabled = false;
  }
}

// ─── MODAL AGREGAR ────────────────────────────────────────────
function openAddModal() {
  document.getElementById('addModal').classList.remove('hidden');
  document.body.style.overflow = 'hidden';
}

function closeAddModal() {
  document.getElementById('addModal').classList.add('hidden');
  document.body.style.overflow = '';
  document.getElementById('addProjectForm').reset();
  document.getElementById('f_sub').innerHTML = '<option value="">Seleccionar macrocategoría primero…</option>';
}

async function handleAddProject(e) {
  e.preventDefault();

  const macroId   = document.getElementById('f_macro').value;
  const subId     = document.getElementById('f_sub').value;
  const macroData = allCategories.macrocategorias?.find(m => m.id === macroId);
  const subData   = macroData?.subcategorias?.find(s => s.id === subId);

  const palabrasClave = document.getElementById('f_palabras').value
    .split(',').map(s => s.trim()).filter(Boolean);
  const productosPropuestos = document.getElementById('f_productos_propuestos').value
    .split(',').map(s => s.trim()).filter(Boolean);
  const productosLogrados = document.getElementById('f_productos_logrados').value
    .split(',').map(s => s.trim()).filter(Boolean);

  const newProject = {
    id:               Date.now(),
    codigo_hermes:    document.getElementById('f_codigo').value.trim() || '—',
    nombre:           document.getElementById('f_nombre').value.trim(),
    objetivo:         document.getElementById('f_objetivo').value.trim(),
    departamento:     document.getElementById('f_departamento').value,
    facultad:         document.getElementById('f_facultad').value.trim(),
    grupo_de_investigacion: document.getElementById('f_grupo').value.trim(),
    macrocategoria_id: macroId,
    macrocategoria:   macroData?.nombre || '',
    subcategoria_id:  subId,
    subcategoria:     subData?.nombre || '',
    año_inicio:       parseInt(document.getElementById('f_año_inicio').value),
    año_fin:          parseInt(document.getElementById('f_año_fin').value) || null,
    estado:           document.getElementById('f_estado').value,
    ods_principal:    document.getElementById('f_ods').value.trim(),
    proteccion_producto: '',
    palabras_clave:   palabrasClave,
    productos_propuestos: productosPropuestos,
    productos_logrados: productosLogrados,
    productos_esperados: [...new Set([...productosPropuestos, ...productosLogrados])]
  };

  try {
    const savedProject = apiAvailable ? await createProject(newProject) : newProject;
    allProjects.push(savedProject);
    if (!apiAvailable) saveProject(savedProject);
    closeAddModal();
    renderAll();
    showToast(`✓ Proyecto "${savedProject.nombre.substring(0,40)}${savedProject.nombre.length > 40 ? '…' : ''}" guardado.`);
  } catch (error) {
    console.error('Error guardando proyecto:', error);
    showToast(error.message || 'Error al guardar el proyecto.');
  }
}

async function createProject(project) {
  const response = await fetch('/api/projects', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(project)
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.detail || 'No se pudo guardar el proyecto en la base de datos.');
  }

  return response.json();
}

// ─── IMPORTACIÓN EXCEL ────────────────────────────────────────
function openImportModal() {
  if (!apiAvailable) {
    showToast('La importación requiere ejecutar el backend FastAPI.');
    return;
  }
  if (currentUser?.role !== 'admin') {
    showToast('Solo un administrador puede actualizar los Excel.');
    return;
  }
  resetImportModal();
  document.getElementById('importModal').classList.remove('hidden');
  document.body.style.overflow = 'hidden';
}

function closeImportModal() {
  document.getElementById('importModal').classList.add('hidden');
  document.body.style.overflow = '';
}

function resetImportModal() {
  importGruFile = null;
  importProductsFile = null;
  document.getElementById('importGruFile').value = '';
  document.getElementById('importProductsFile').value = '';
  document.getElementById('importGruFileName').textContent = 'Formato permitido: .xlsx o .xls';
  document.getElementById('importProductsFileName').textContent = 'Formato permitido: .xlsx o .xls';
  document.getElementById('importSummary').classList.add('hidden');
  document.getElementById('importSummary').innerHTML = '';
  document.getElementById('importConfirmActions').classList.add('hidden');
}

function handleImportFileChange(e, kind) {
  document.getElementById('importConfirmActions').classList.add('hidden');
  const file = e.target.files?.[0] || null;
  if (kind === 'gru') {
    importGruFile = file;
    document.getElementById('importGruFileName').textContent = file
      ? file.name
      : 'Formato permitido: .xlsx o .xls';
    return;
  }

  importProductsFile = file;
  document.getElementById('importProductsFileName').textContent = file
    ? file.name
    : 'Formato permitido: .xlsx o .xls';
}

async function previewExcelImport() {
  if (!importGruFile && !importProductsFile) {
    showToast('Selecciona al menos un reporte.');
    return;
  }

  setImportLoading(true, 'Analizando…');
  try {
    const summary = await sendExcelImport(true);
    renderImportSummary(summary);
    document.getElementById('importConfirmActions').classList.remove('hidden');
  } catch (error) {
    console.error('Error importando Excel:', error);
    showToast(error.message || 'No se pudo analizar el Excel.');
  } finally {
    setImportLoading(false, 'Vista previa');
  }
}

async function confirmExcelImport() {
  if (!importGruFile && !importProductsFile) {
    showToast('Selecciona al menos un reporte.');
    return;
  }

  setImportLoading(true, 'Actualizando…');
  setImportConfirmLoading(true);
  renderImportStatus('Actualizando…');
  try {
    const summary = await sendExcelImport(false);
    if (Array.isArray(summary.projects)) {
      allProjects = summary.projects;
    } else {
      await loadData();
    }
    initFilters();
    renderAll();
    renderImportSummary(summary);
    showToast('Base de proyectos actualizada desde Excel.');
  } catch (error) {
    console.error('Error confirmando importación:', error);
    showToast(error.message || 'No se pudo actualizar la base.');
  } finally {
    setImportLoading(false, 'Vista previa');
    setImportConfirmLoading(false);
  }
}

async function sendExcelImport(dryRun) {
  const formData = new FormData();
  if (importGruFile) formData.append('gru_file', importGruFile);
  if (importProductsFile) formData.append('products_file', importProductsFile);
  const response = await fetch(`/api/projects/import-excel?dry_run=${dryRun}`, {
    method: 'POST',
    body: formData
  });

  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.detail || 'No se pudo procesar el Excel.');
  }
  return data;
}

function renderImportSummary(summary) {
  const labels = [
    ['archivos', 'Archivos'],
    ['proyectos_en_excel', 'Proyectos en Excel'],
    ['cambios_financieros','Proyectos con cambios financieros'],
    ['nuevos_importes','Nuevos importes'],
    ['importes_invalidos','Importes no interpretables'],
    ['contradicciones_financieras','Contradicciones financieras'],
    ['cambios_financiacion','Cambios en presupuesto registrado'],
    ['nuevas_revisiones','Nuevos pendientes de ejecución'],
    ['conflictos_manuales','Diferencias con valores manuales'],
    ['proyectos_elegibles', 'Cumplen los criterios'],
    ['anterior_2016', 'Propuesta anterior a 2016'],
    ['sin_fecha', 'Sin fecha válida'],
    ['texto_incompleto', 'Sin resumen u objetivo'],
    ['sin_titulo', 'Sin título'],
    ['proyectos_nuevos', 'Proyectos nuevos'],
    ['proyectos_actualizados', 'Proyectos actualizados'],
    ['proyectos_sin_cambios', 'Proyectos sin cambios'],
    ['proyectos_sin_codigo', 'Proyectos sin código'],
    ['proyectos_autoclasificados', 'Clasificados por modelo'],
    ['proyectos_pendientes_clasificacion', 'Pendientes de clasificación manual'],
    ['clasificaciones_revisadas_conservadas', 'Clasificaciones revisadas conservadas'],
    ['dry_run', 'Modo vista previa']
  ];

  const html = labels.map(([key, label]) => `
    <div class="import-summary-row">
      <span>${label}</span>
      <strong>${escapeHtml(formatSummaryValue(summary[key] ?? summary.descartados?.[key] ?? 0))}</strong>
    </div>
  `).join('');

  const errors = (summary.errores || []).map(err => `
    <div class="import-summary-row">
      <span>Error</span>
      <strong>${escapeHtml(err)}</strong>
    </div>
  `).join('');
  const warnings = (summary.advertencias || []).map(warning => `
    <div class="import-summary-row">
      <span>Advertencia</span>
      <strong>${escapeHtml(warning)}</strong>
    </div>
  `).join('');

  const box = document.getElementById('importSummary');
  const counts = [['modalidad', institutionalModes], ['regalias', royaltyOptions]]
    .map(([key, options]) => options.map(label => `<div class="import-summary-row">
      <span>${key === 'modalidad' ? 'Modalidad' : 'Regalías'} · ${label}</span>
      <strong>${Number(summary[key]?.[label] || 0)}</strong></div>`).join('')).join('');
  box.innerHTML = html + '<h4>Catálogo resultante</h4>' + counts + warnings + errors;
  box.classList.remove('hidden');
}

function renderImportStatus(title) {
  const box = document.getElementById('importSummary');
  box.innerHTML = `
    <div class="import-status">
      <span class="import-spinner"></span>
      <div>
        <strong>${title}</strong>
      </div>
    </div>
  `;
  box.classList.remove('hidden');
}

function formatSummaryValue(value) {
  if (typeof value === 'boolean') return value ? 'Sí' : 'No';
  if (Array.isArray(value)) return value.join(' · ');
  if (value === null || value === undefined || value === '') return '—';
  return value;
}

function setImportLoading(isLoading, label) {
  const btn = document.getElementById('btnPreviewImport');
  btn.disabled = isLoading;
  btn.textContent = label;
}

function setImportConfirmLoading(isLoading) {
  document.getElementById('btnConfirmImport').disabled = isLoading;
  document.getElementById('btnResetImport').disabled = isLoading;
  document.getElementById('cancelImport').disabled = isLoading;
}

// ─── PERSISTENCIA LOCAL ───────────────────────────────────────
function getSavedProjects() {
  try {
    return JSON.parse(localStorage.getItem('unal_proyectos_extra') || '[]');
  } catch { return []; }
}

function saveProject(project) {
  const saved = getSavedProjects();
  saved.push(project);
  localStorage.setItem('unal_proyectos_extra', JSON.stringify(saved));
}

// ─── VISTA ────────────────────────────────────────────────────
function setView(mode) {
  viewMode = mode;
  document.getElementById('btnGrid').classList.toggle('active',  mode === 'grid');
  document.getElementById('btnTable').classList.toggle('active', mode === 'table');
  document.getElementById('btnCharts').classList.toggle('active', mode === 'charts');
  renderAll();
}

// ─── LIMPIAR FILTROS ──────────────────────────────────────────
function clearFilters() {
  filters = { search: '' };
  document.getElementById('searchInput').value = '';
  renderCatalogFilters();
  renderAll();
}

// ─── TOAST ────────────────────────────────────────────────────
function showToast(msg) {
  const t = document.createElement('div');
  t.className = 'toast';
  t.textContent = msg;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 3800);
}

// ─── HELPERS ──────────────────────────────────────────────────
function estadoClass(estado) {
  const classes = {
    'Aprobado': 'estado-aprobado',
    'Aprobado por OCAD': 'estado-aprobado-ocad',
    'Banco Financiable': 'estado-banco-financiable',
    'Cancelado': 'estado-cancelado',
    'Elegible': 'estado-elegible',
    'En ejecución': 'estado-ejecucion',
    'En Legalización': 'estado-legalizacion',
    'Finalizado': 'estado-finalizado',
    'Ingresando Proyecto': 'estado-ingresando',
    'No aprobado': 'estado-no-aprobado',
    'No cumplió requisitos': 'estado-no-requisitos',
    'Propuesto': 'estado-propuesto',
    'Suspendido': 'estado-suspendido'
  };
  return classes[estado] || 'estado-otro';
}

function chartColor(index) {
  const colors = ['#11897D', '#162A63', '#B1C92E', '#0F8C80', '#3b82f6', '#f59e0b', '#8b5cf6', '#ef4444', '#10b981', '#f97316'];
  return colors[index % colors.length];
}

function statusColor(label) {
  const colors = {
    'Aprobado': '#16a34a',
    'Aprobado por OCAD': '#059669',
    'Banco Financiable': '#ca8a04',
    'Cancelado': '#dc2626',
    'Elegible': '#65a30d',
    'En ejecución': '#0d9488',
    'En Legalización': '#0284c7',
    'Finalizado': '#4f46e5',
    'Ingresando Proyecto': '#9333ea',
    'No aprobado': '#e11d48',
    'No cumplió requisitos': '#64748b',
    'Propuesto': '#ea580c',
    'Suspendido': '#d97706'
  };
  return colors[label] || '#6b7280';
}

function protectionColor(label) {
  if (label === 'Si') return '#11897D';
  if (label === 'No') return '#66728B';
  if (label === 'No ; Si') return '#B1C92E';
  return '#cbd5e1';
}

function shortCat(name) {
  if (!name) return '';
  return name.length > 28 ? name.substring(0, 28) + '…' : name;
}
