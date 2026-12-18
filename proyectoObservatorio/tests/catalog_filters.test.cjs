const { readFileSync } = require('node:fs');
const { test } = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');

const app = readFileSync('js/app.js', 'utf8');
test('OR dentro de un filtro, AND entre filtros y un registro por proyecto', () => {
  const context = vm.createContext({ document: { addEventListener() {} } });
  vm.runInContext(app, context);
  const result = vm.runInContext(`
    allProjects = [
      { id: 1, grupos: ['Grupo Á', 'Grupo B'], directores: ['Ana Gómez'], año_inicio: 2024, estado: 'Activo' },
      { id: 2, grupos: ['Grupo B'], directores: ['ANA GOMEZ'], año_inicio: 2025, estado: 'Finalizado' },
      { id: 3, grupos: ['Grupo A'], directores: ['Otra persona'], año_inicio: 2023, estado: 'Activo' },
      { id: 4, grupo_de_investigacion: 'Grupo C y Grupo B', directores: ['Ana Gómez'], año_inicio: 2024, estado: 'En trámite' }
    ];
    filters.group = new Set(['grupo a', 'grupo b']);
    filters.director = new Set(['ana gomez']);
    filters.year = new Set(['2024', '2025']);
    filters.estado = new Set(['activo', 'finalizado']);
    JSON.stringify({
      ids: getFiltered().map(p => p.id),
      groups: countMany(allProjects, groupsOf),
      directors: countMany(allProjects, p => p.directores)
    });
  `, context);
  assert.deepEqual(JSON.parse(result), {
    ids: [1, 2],
    groups: { 'Grupo Á': 2, 'Grupo B': 3, 'Grupo C': 1 },
    directors: { 'Ana Gómez': 3, 'Otra persona': 1 }
  });
});

test('los indicadores separan ejecución y financiación por estado', () => {
  const context = vm.createContext({document:{addEventListener(){}}});
  vm.runInContext(app,context);
  const result = vm.runInContext(`
    const rows = [
      {finanzas:{finalizado:true, interna:'300', ejecutado:'0'}},
      {finanzas:{finalizado:false, aplica_presupuesto:true, interna:'50', ejecutado:'400'}}
    ];
    JSON.stringify([fundingStats(rows,'interna').amount,fundingStats(rows,'ejecutado').amount])
  `,context);
  assert.deepEqual(JSON.parse(result),['50','0']);
});

test('el filtro y la cabecera usan solo los tipos del catálogo', () => {
  const box = { innerHTML: '', parentElement:{}, querySelector(){return null;} };
  const doc = {
    addEventListener() {},
    getElementById(id) {
      if (id === 'detailContent') return box;
      if (id === 'detailModal') return { classList: { remove() {} } };
      return null;
    },
    body: { style: {} }
  };
  const context = vm.createContext({ document: doc });
  vm.runInContext(app, context);
  const result = vm.runInContext(`
    allProjects = [
      { id: 1, nombre: 'Proyecto', macrocategoria_id: 'M06', macrocategoria: 'Bioeconomía',
        institucional: {modalidad: 'Convocatoria externa', regalias: 'Sí', originales: [{tipo_proyecto: 'Proyecto de investigación'}]},
        directores: ['Ana Gómez'] },
      { id: 2, tipos_catalogo: [] }
    ];
    filters.mode = new Set(['convocatoria externa','jornada docente']); filters.royalty = new Set(['con regalias identificadas']);
    openDetailModal(allProjects[0]);
    JSON.stringify(getFiltered().map(p => p.id));
  `, context);
  assert.deepEqual(JSON.parse(result), [1]);
  assert.match(box.innerHTML, /detail-project-type">Convocatoria externa/);
  assert.match(box.innerHTML, /detail-project-type">Regalías/);
  assert.match(box.innerHTML, /Profesor \/ Director<\/div>\s*<div class="meta-item-val">Ana Gómez/);
  assert.doesNotMatch(box.innerHTML, /Datos complementarios|Información de las fuentes/);
  assert.doesNotMatch(box.innerHTML, /toggleProjectEdit|classificationForm/);
  vm.runInContext("currentUser={role:'admin'};openDetailModal(allProjects[0]);",context);
  assert.match(box.innerHTML,/toggleProjectEdit/);
  assert.doesNotMatch(box.innerHTML,/classificationForm|detail-audit/);
  vm.runInContext('openDetailModal(allProjects[0],true)',context);
  assert.match(box.innerHTML,/classificationForm/);
  vm.runInContext('openDetailModal(allProjects[0])',context);
  assert.doesNotMatch(box.innerHTML,/classificationForm/);
});

test('usa los profesores de la copia local si la API no está disponible', async () => {
  const snapshot = [{id:1,codigo_hermes:'20895',directores:['Ana Gómez']}];
  const notice = { textContent: '', classList: { toggle() {} } };
  const doc = { addEventListener() {}, getElementById: () => notice };
  const context = vm.createContext({
    document: doc,
    localStorage: { getItem: () => null },
    fetch: async url => {
      if (url.startsWith('/api/')) throw new Error('API no disponible');
      return { ok: true, json: async () => url.endsWith('proyectos_from_db.json') ? snapshot : {} };
    }
  });
  vm.runInContext(app, context);
  const updated = await vm.runInContext(`
    loadData().then(() => {
      filters.director = new Set([displayKey('Ana Gómez')]);
      return JSON.stringify(getFiltered().find(p => p.codigo_hermes === '20895').directores);
    });
  `, context);
  assert.deepEqual(JSON.parse(updated), ['Ana Gómez']);
  assert.match(notice.textContent, /copia local/);
});

test('sin evidencia incluye No y No determinada, y el buscador ignora tildes', () => {
  const context = vm.createContext({document: {addEventListener() {}}});
  vm.runInContext(app, context);
  const result = vm.runInContext(`
    allProjects = ['Sí','No','No determinada'].map((regalias,id) => ({
      id, institucional: { regalias }, directores: ['María Gómez']
    }));
    filters.royalty = new Set(['sin evidencia de regalias']);
    filters.search = 'maria gomez';
    JSON.stringify(getFiltered().map(p => p.id))
  `,context);
  assert.deepEqual(JSON.parse(result),[1,2]);
});

test('finanzas de una selección de dos grupos, sin repetir proyectos ni redondear importes', () => {
  const elements = { fundingBreakdown:{value:'group'},fundingMetric:{value:'total'},chartFunding:{},fundingCards:{} };
  const doc = {addEventListener(){},getElementById:id=>elements[id]};
  const context = vm.createContext({document:doc});
  vm.runInContext(app,context);
  const result = vm.runInContext(`
    allProjects=['0.10','0.20',null].map((total,id)=>({
      id,grupos:['A','B'],estado:'Activo',finanzas:{total,aplica_presupuesto:true,finalizado:false,moneda:'COP'}
    }));
    filters.group=new Set(['a','b']);
    filters.estado=new Set(['activo','finalizado']);
    renderFundingChart([...getFiltered(),allProjects[0]]);
    JSON.stringify(fundingStats(getFiltered(),'total'))
  `,context);
  assert.deepEqual(JSON.parse(result),{amount:'0.30',count:2,total:3,missing:1,percent:66.7});
  assert.match(elements.fundingCards.innerHTML,/0,3 COP/);
  assert.match(elements.chartFunding.innerHTML,/solaparse/);
});

test('la ficha y los indicadores omiten los estados sin presupuesto ni ejecución', () => {
  const context = vm.createContext({document:{addEventListener(){}}});
  vm.runInContext(app,context);
  const result = vm.runInContext(`
    const excluded = {finanzas:{finalizado:false, aplica_presupuesto:false,interna:'900'}};
    const missing = {finanzas:{finalizado:false, aplica_presupuesto:true,total:null}};
    JSON.stringify([renderFundingDetail(excluded), renderFundingDetail(missing),
      fundingStats([excluded,missing],'interna')])
  `, context);
  const [excluded,missing,stats]=JSON.parse(result);
  assert.equal(excluded,'');
  assert.match(missing,/Presupuesto no registrado/);
  assert.equal(stats.total,1);
  assert.equal(stats.amount,null);
});

test('fuentes independientes, cero registrado y proyectos compartidos', () => {
  const elements = { fundingBreakdown:{value:'group'},fundingMetric:{value:'resources'},chartFunding:{},fundingCards:{} };
  const ctx=vm.createContext({document:{addEventListener(){},getElementById:id=>elements[id]}});
  vm.runInContext(app,ctx);
  vm.runInContext(`
    const rows=[['0',null],[null,'50'],['25','25'],[null,null]].map(([interna,externa],id)=>({
      id,grupos:['A','B'],finanzas:{interna,externa,aplica_presupuesto:true,total:sumAmounts([interna,externa].filter(v=>v!=null))}
    }));
    renderFundingChart([...rows,rows[2]]);
  `,ctx);
  const html=elements.chartFunding.innerHTML;
  assert.match(elements.fundingCards.innerHTML,/3 de 4 proyectos/);
  assert.match(html,/--share:25%/);
  for(const label of ['Solo interna','Solo externa','Ambas fuentes','Sin presupuesto registrado'])
    assert.ok(html.includes(label+' · 1'));
  assert.doesNotMatch(html,/sin dato|NaN/);
  assert.match(html,/esta fuente registrada: 2/);
  vm.runInContext('renderFundingChart(rows.slice(0,1))',ctx);
  assert.match(elements.chartFunding.innerHTML,/0 COP/);
  assert.doesNotMatch(elements.chartFunding.innerHTML,/--share:|NaN/);
});

test('CSV respeta el estado financiero y conserva ceros, decimales y campos vacíos', () => {
  const ctx=vm.createContext({document:{addEventListener(){}}});
  vm.runInContext(app,ctx);
  const rows=vm.runInContext(`
    JSON.stringify([
      {aplica_presupuesto:true, interna:'0', externa:'120.25', total:'120.25', ejecutado:'10'},
      {aplica_presupuesto:true, interna:null, externa:'50', total:'50'},
      {finalizado:true, interna:'50', externa:'90', total:'140', ejecutado:'0'},
      {finalizado:true, ejecutado:null},
      {aplica_presupuesto:false, interna:'99', ejecutado:'10'},
      null
    ].map(finanzas=>financialCsvValues({finanzas}).map(escapeCsvValue).join(',')))
  `,ctx);
  assert.deepEqual(JSON.parse(rows),['0,120.25,120.25,',',50,50,',',,,0',',,,',',,,',',,,']);
});

function catalogScenario(script) {
  const ctx=vm.createContext({document:{addEventListener(){}}});
  vm.runInContext(app,ctx);
  return JSON.parse(vm.runInContext(script,ctx));
}

test('HERMES exacto primero, respetando otras selecciones',()=>{
  assert.deepEqual(catalogScenario(`
    allProjects=[{id:1,codigo_hermes:'1234',estado:'A'},{id:2,codigo_hermes:'123',estado:'B'}];
    filters.search='123';
    const ids=()=>getFiltered().map(p=>p.id);
    const before=ids();
    filters.estado=new Set(['a']);
    JSON.stringify([before,ids()])
  `),[[2,1],[1]]);
});

test('el catálogo conserva modalidad y año de propuesta sin filtro de tipo',()=>{
  assert.deepEqual(catalogScenario(`
    const fields = Object.fromEntries(filterFields.map(([key,label])=>[key,label]));
    JSON.stringify([fields.year,fields.mode,'type' in fields])
  `),['Año de propuesta','Modalidad del proyecto',false]);
});

test('grupo virtual fuera del directorio',()=>{
  assert.deepEqual(catalogScenario(`
    allProjects=[{id:1,grupos:[]},{id:2,grupos:['G']}];
    filters.group=new Set(['sin grupo registrado','g']);
    const ids=()=>getFiltered().map(p=>p.id);
    const before=ids();
    filters.group.delete('g');
    JSON.stringify([before,ids(),groupsOf(allProjects[0])])
  `),[[1,2],[1],[]]);
});

test('macro y subcategoría requieren una misma asociación',()=>{
  assert.deepEqual(catalogScenario(`
    const a={macrocategoria:'A',subcategoria_id:'1',subcategoria:'Uno'};
    const b={macrocategoria:'B',subcategoria_id:'2',subcategoria:'Dos'};
    allProjects=[{categorias_manuales:[a,b]}];
    filters.macro=new Set(['a']);
    filters.sub=new Set(['2 dos']);
    const before=getFiltered().length;
    filters.macro.add('b');
    JSON.stringify([before,getFiltered().length])
  `),[0,1]);
});

test('la ficha oculta el tipo genérico y conserva los tipos específicos', () => {
  const [generic, specific] = catalogScenario(`
    const generic = 'Proyecto o programa de investigación';
    JSON.stringify([
      projectTypeLine({tipos_originales:[generic]}, []),
      projectTypeLine({tipos_originales:[generic,'Proyecto de Tesis']}, [])
    ])
  `);
  assert.equal(generic, '');
  assert.match(specific, /Proyecto de Tesis/);
  assert.doesNotMatch(specific, /programa de investigación/);
});
